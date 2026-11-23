"""Real app entry points, fictional loopback replica-set fixtures only."""
from copy import deepcopy
import os
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from backend.tests.test_control_change_mongo import MongoControlFixture
from backend.app import backup_controls as controls,control_journal as journal,control_hooks
from backend.app.control_change import ControlChange
from backend.app.control_fence import ANCHOR,MongoControlFence
from backend.app.maintenance_lease import MaintenanceLease
from backend.app.lifecycle import AccountLifecycle
from backend.app.repositories import MongoRepository
from backend.app.identity import IdentityStore,digest
from backend.app.workspaces import StorageError


@unittest.skipUnless(os.environ.get('PDW_TEST_CONTROL_MONGO')=='1',
                     'Set PDW_TEST_CONTROL_MONGO=1 for fictional app control-hook integration.')
class MongoControlHookTests(MongoControlFixture):
    def setUp(self):
        super().setUp();self.policy_clock=None
        self.db.users.update_one({'_id':self.user['_id']},{'$set':{
            'subject':'auth0|fictional-owner','issuer':'https://fictional.invalid/','email':'fictional@example.invalid',
            'email_verified':True,'lifecycle_version':'fictional-initial'}})
        self.service=control_hooks.JournaledControls(self.db,self.coordinator)
        self.envpatch=patch.dict(os.environ,{'PDW_CONTROL_JOURNAL_ENABLED':'1','PDW_CONTROL_EPOCH':self.epoch,
                                           'PDW_CONTROL_ROOT_SHA256':self.root})
        self.envpatch.start();self.addCleanup(self.envpatch.stop)
        self.factorypatch=patch.object(control_hooks,'configured_controls',side_effect=lambda db:self.service)
        self.factorypatch.start();self.addCleanup(self.factorypatch.stop)
        self.lifecycle=AccountLifecycle(self.db);self.repo=MongoRepository(self.db);self.identity=IdentityStore(self.db)

    def coordinator(self,upload=None):
        lease=MaintenanceLease(self.db,name='control_journal')
        return ControlChange(key=self.key,source_id=self.source,epoch=self.epoch,root_sha256=self.root,
            lease=lease,fence=MongoControlFence(self.db,lease),
            read_history=lambda:{'provider_listing_completed':True,'records':list(self.log)},
            upload=self.upload if upload is None else upload,
            clock=lambda:time.time() if self.policy_clock is None else self.policy_clock)

    def state(self):
        return journal.inspect_history(self.log,self.key,self.source,self.root,
                                       clock=time.time() if self.policy_clock is None else self.policy_clock)

    def source_user(self):return self.db.users.find_one({'_id':self.user['_id']})

    def test_account_request_and_cancellation_are_journaled_and_old_sessions_are_removed(self):
        user=self.source_user()
        self.db.app_sessions.insert_one({'_id':'fictional-session','owner_id':user['_id'],'lifecycle_version':user['lifecycle_version']})
        result=self.lifecycle.request(user,uuid4())
        self.assertEqual(result['account_state'],'pending_deletion');self.assertEqual(self.db.app_sessions.count_documents({}),0)
        pending=self.source_user();self.assertEqual(self.state()['users'],[controls.project_user(pending)])
        self.assertTrue(self.lifecycle.restore(pending)['restored'])
        restored=self.source_user();self.assertEqual(restored['state'],'active')
        self.assertEqual(restored['deletion_notice']['status'],'cancelled')
        self.assertEqual(self.state()['users'],[controls.project_user(restored)])
        self.assertEqual(len(self.log),5)

    def test_identity_registration_uses_write_ahead_control_before_creating_session(self):
        token=self.identity.create_session('https://fictional.invalid/','auth0|new-user','new@example.invalid',True,time.time())
        owner='user_'+digest('https://fictional.invalid/\0auth0|new-user')
        self.assertEqual(self.db.app_sessions.find_one({'_id':digest(token)})['owner_id'],owner)
        self.assertIn({'_id':owner,'state':'active'},self.state()['users'])
        size=len(self.log)
        self.identity.create_session('https://fictional.invalid/','auth0|new-user','new@example.invalid',True,time.time())
        self.assertEqual(len(self.log),size)

    def test_workspace_delete_suppresses_history_without_touching_other_owners(self):
        self.db.decisions.insert_one({'_id':'other:work','owner_id':'other','id':'work','revision':1,'state':{'fictional':True}})
        self.db.snapshots.insert_one({'_id':'fictional-review','owner_id':self.user['_id'],'decision_id':'fictional-work'})
        self.repo.delete(self.user['_id'],'fictional-work',1)
        with self.assertRaises(StorageError):self.repo.get(self.user['_id'],'fictional-work')
        self.assertEqual(self.db.snapshots.count_documents({'owner_id':self.user['_id']}),0)
        self.assertIsNotNone(self.db.decisions.find_one({'_id':'other:work'}))
        self.assertEqual(self.state()['deletion_ledger'][0]['_id'],'workspace:'+self.workspace['_id'])
        size=len(self.log);self.repo.delete(self.user['_id'],'fictional-work',1)
        self.assertEqual(len(self.log),size)

    def test_failed_delivery_does_not_create_account_or_apply_workspace_delete(self):
        def unavailable(blob):raise RuntimeError('PRIVATE provider exception')
        self.service=control_hooks.JournaledControls(self.db,lambda:self.coordinator(unavailable))
        with self.assertRaises(StorageError) as error:self.repo.delete(self.user['_id'],'fictional-work',1)
        self.assertNotIn('PRIVATE',str(error.exception))
        self.assertEqual(self.db.decisions.find_one({'_id':self.workspace['_id']}),self.workspace)
        with self.assertRaises(StorageError):self.identity.create_session('https://fictional.invalid/','auth0|new','new@example.invalid',True,time.time())
        self.assertEqual(self.db.users.count_documents({}),1)

    def test_uncertain_commit_blocks_affected_owner_private_session_until_reconciled(self):
        owner=self.user['_id'];token='fictional-token';stamp=time.time()
        self.db.app_sessions.insert_one({'_id':digest(token),'owner_id':owner,'absolute_until':stamp+3600,
                                         'last_active':stamp,'lifecycle_version':'fictional-initial'})
        def uncertain(blob):
            result=self.upload(blob)
            if journal.open_record(blob,self.key,self.source)['kind']=='commit':raise RuntimeError('PRIVATE timeout')
            return result
        self.service=control_hooks.JournaledControls(self.db,lambda:self.coordinator(uncertain))
        with self.assertRaises(StorageError):self.repo.delete(owner,'fictional-work',1)
        anchor=self.db.control_journal_state.find_one({'_id':ANCHOR})
        self.assertEqual(anchor['phase'],'applied');self.assertEqual(anchor['owner_id'],owner)
        with self.assertRaises(StorageError) as error:self.identity.session(token)
        self.assertEqual(error.exception.status,503)

    def test_recovery_deadline_expiring_during_delivery_aborts_without_restoration(self):
        stamp=time.time();deadline=stamp+2
        pending={**self.source_user(),'state':'pending_deletion','deletion_id':'fictional-deletion',
                 'delete_requested_at':deadline-controls.RETENTION_SECONDS,'delete_after':deadline}
        self.db.users.replace_one({'_id':pending['_id']},pending)
        checkpoint=controls.seal_controls([controls.project_user(pending)],[],self.key,self.source,clock=stamp)
        self.log=[journal.baseline(checkpoint,self.key,self.source,clock=stamp)]
        self.root=journal.fingerprint(self.log[0]);self.epoch=journal.open_record(self.log[0],self.key,self.source)['epoch']
        self.db.control_journal_state.update_one({'_id':ANCHOR},{'$set':{'epoch':self.epoch,'root_sha256':self.root,
            'head_sha256':self.root,'next_sequence':1,'phase':'ready'}})
        os.environ['PDW_CONTROL_EPOCH']=self.epoch;os.environ['PDW_CONTROL_ROOT_SHA256']=self.root
        def delayed(blob):
            result=self.upload(blob)
            if journal.open_record(blob,self.key,self.source)['kind']=='prepare':
                time.sleep(max(0,deadline-time.time())+0.05)
            return result
        self.service=control_hooks.JournaledControls(self.db,lambda:self.coordinator(delayed))
        with self.assertRaises(StorageError) as error:self.lifecycle.restore(pending)
        self.assertEqual(error.exception.code,'recovery_closed')
        self.assertEqual(self.source_user()['state'],'pending_deletion')
        self.assertEqual(self.source_user()['delete_after'],deadline)
        self.assertEqual(journal.open_record(self.log[-1],self.key,self.source)['kind'],'abort')

    def test_purge_provider_retry_keeps_cutoff_and_never_reopens_recovery(self):
        self.lifecycle.request(self.source_user(),uuid4());pending=self.source_user()
        deadline=pending['delete_after'];self.policy_clock=deadline
        self.db.decisions.insert_one({'_id':'other:work','owner_id':'other','id':'work','revision':1})
        def unavailable(subject):raise RuntimeError('PRIVATE provider exception')
        counts=self.lifecycle.purge_due(unavailable,clock=deadline)
        self.assertEqual(counts,{'completed':0,'retry_pending':1})
        self.assertEqual(self.source_user()['state'],'purging')
        self.assertEqual(self.db.decisions.count_documents({'owner_id':pending['_id']}),0)
        marker=deepcopy(self.db.deletion_ledger.find_one({'_id':'account:'+pending['_id']}))
        self.assertEqual(marker['backup_removal_due'],deadline+controls.RETENTION_SECONDS)
        with self.assertRaises(StorageError):self.lifecycle.restore(self.source_user(),clock=deadline)
        self.policy_clock=deadline+61;calls=[]
        self.assertEqual(self.lifecycle.purge_due(calls.append,clock=deadline+61),{'completed':1,'retry_pending':0})
        self.assertEqual(calls,['auth0|fictional-owner']);self.assertEqual(self.source_user()['state'],'deleted')
        latest=self.db.deletion_ledger.find_one({'_id':marker['_id']})
        for field in ('delete_after','requested_at','active_purged_at','backup_removal_due'):
            self.assertEqual(latest[field],marker[field])
        self.assertEqual(self.state()['users'],[{'_id':pending['_id'],'state':'deleted'}])
        self.assertIsNotNone(self.db.decisions.find_one({'_id':'other:work'}))


@unittest.skipUnless(os.environ.get('PDW_TEST_CONTROL_MONGO')=='1',
                     'Set PDW_TEST_CONTROL_MONGO=1 for restart-safe source verification.')
class MongoControlRestartTests(MongoControlFixture):
    coordinator=MongoControlHookTests.coordinator
    source_user=MongoControlHookTests.source_user

    def setUp(self):
        super().setUp();self.policy_clock=None
        self.db.users.update_one({'_id':self.user['_id']},{'$set':{
            'subject':'auth0|fictional-owner','issuer':'https://fictional.invalid/',
            'email':'fictional@example.invalid','email_verified':True,'lifecycle_version':'initial'}})
        self.service=control_hooks.JournaledControls(self.db,self.coordinator)

    def interrupt_commit(self):
        def uncertain(blob):
            result=self.upload(blob)
            if journal.open_record(blob,self.key,self.source,clock=self.policy_clock)['kind']=='commit':
                raise RuntimeError('Fictional accepted outcome, lost acknowledgement.')
            return result
        self.service=control_hooks.JournaledControls(self.db,lambda:self.coordinator(uncertain))

    def restart(self):
        # Drop the old service and its closures. Only persisted Mongo records,
        # encrypted off-site records and saved pins survive this boundary.
        self.service=control_hooks.JournaledControls(self.db,self.coordinator)
        return self.service.reconcile()

    def test_request_and_cancellation_reconcile_from_persisted_state(self):
        self.db.app_sessions.insert_one({'_id':'old','owner_id':self.user['_id'],'lifecycle_version':'initial'})
        self.interrupt_commit()
        with self.assertRaises(StorageError):self.service.request(self.source_user(),uuid4())
        self.assertEqual(self.restart()['outcome'],'commit')
        self.assertEqual(self.db.app_sessions.count_documents({}),0)
        self.interrupt_commit()
        with self.assertRaises(StorageError):self.service.restore(self.source_user())
        self.assertEqual(self.restart()['outcome'],'commit')
        self.assertEqual(self.source_user()['state'],'active')
        self.assertEqual(self.source_user()['deletion_notice']['status'],'cancelled')

    def test_registration_and_workspace_delete_reconcile_without_original_callbacks(self):
        issuer='https://fictional.invalid/';subject='auth0|fresh'
        owner='user_'+digest(issuer+'\0'+subject)
        self.interrupt_commit()
        with self.assertRaises(StorageError):self.service.register(owner,issuer,subject,'fresh@example.invalid',True,time.time())
        self.assertEqual(self.restart()['outcome'],'commit')
        self.db.snapshots.insert_one({'_id':'review','owner_id':self.user['_id'],'decision_id':'fictional-work'})
        self.interrupt_commit()
        with self.assertRaises(StorageError):self.service.delete_workspace(self.user['_id'],'fictional-work',1)
        self.assertEqual(self.restart()['outcome'],'commit')
        self.assertEqual(self.db.snapshots.count_documents({}),0)
        self.assertIsNone(self.db.decisions.find_one({'_id':self.workspace['_id']}).get('state'))

    def test_purge_reconciliation_never_repeats_provider_deletion_or_moves_cutoff(self):
        self.service.request(self.source_user(),uuid4());deadline=self.source_user()['delete_after']
        self.policy_clock=deadline;calls=[]
        self.interrupt_commit()
        self.assertEqual(self.service.purge_due(calls.append,clock=deadline),{'completed':0,'retry_pending':1})
        self.assertEqual(calls,[])
        self.assertEqual(self.restart()['outcome'],'commit')
        marker=deepcopy(self.db.deletion_ledger.find_one({'_id':'account:'+self.user['_id']}))
        self.policy_clock=deadline+61;self.interrupt_commit()
        self.assertEqual(self.service.purge_due(calls.append,clock=deadline+61),{'completed':0,'retry_pending':1})
        self.assertEqual(calls,['auth0|fictional-owner'])
        self.assertEqual(self.restart()['outcome'],'commit')
        self.assertEqual(calls,['auth0|fictional-owner']);self.assertEqual(self.source_user()['state'],'deleted')
        final=self.db.deletion_ledger.find_one({'_id':marker['_id']})
        for field,value in marker.items():self.assertEqual(final[field],value)

    def test_extra_suppression_or_stale_session_keeps_recovery_blocked(self):
        self.interrupt_commit()
        with self.assertRaises(StorageError):self.service.request(self.source_user(),uuid4())
        self.db.app_sessions.insert_one({'_id':'stale','owner_id':self.user['_id'],'lifecycle_version':'initial'})
        with self.assertRaises(StorageError):self.restart()
        self.assertEqual(self.db.control_journal_state.find_one({'_id':ANCHOR})['phase'],'applied')
        self.db.app_sessions.delete_one({'_id':'stale'})
        self.db.deletion_ledger.insert_one({'_id':'workspace:'+self.workspace['_id'],'kind':'workspace',
            'owner_id':self.user['_id'],'decision_id':'fictional-work','deleted_at':'2026-11-22T00:00:00Z'})
        with self.assertRaises(StorageError):self.restart()
        self.assertEqual(self.db.control_journal_state.find_one({'_id':ANCHOR})['phase'],'applied')


if __name__=='__main__':unittest.main()

"""Automatic handover in real fictional replica-set DBs; no provider calls."""
from copy import deepcopy
import os
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

from backend.tests.test_control_change_mongo import MongoControlFixture
from backend.tests.test_control_auto import FakeRegistry
from backend.app import control_journal as journal,backup_controls as controls
from backend.app.backup_staging import SOURCE
from backend.app.control_auto import AutomaticRotation,AutomaticBootstrap,ROTATE_SECONDS,MAX_UPLOAD_ATTEMPTS
from backend.app.control_bootstrap import ControlBootstrap,STOPPED_CONFIRMATION
from backend.app.control_budget import ControlBudget
from backend.app.control_change import ControlChange,ControlChangeError
from backend.app.control_fence import ANCHOR,MongoControlFence
from backend.app.control_hooks import assert_session_policy
from backend.app.control_registry import initial_pointer,next_pointer
from backend.app.maintenance_lease import MaintenanceLease
from backend.app.workspaces import StorageError


@unittest.skipUnless(os.environ.get('PDW_TEST_CONTROL_MONGO')=='1',
                     'Set PDW_TEST_CONTROL_MONGO=1 for fictional automatic rotation.')
class MongoAutomaticControlTests(MongoControlFixture):
    def setUp(self):
        super().setUp();self.source=SOURCE;self.clock=time.time();self.upload_count=0
        checkpoint=controls.seal_controls([self.user],[],self.key,self.source,clock=self.clock)
        self.log=[journal.baseline(checkpoint,self.key,self.source,clock=self.clock)]
        self.root=journal.fingerprint(self.log[0]);self.epoch=journal.open_record(self.log[0],self.key,self.source)['epoch']
        self.histories={self.epoch:self.log};self.registry=FakeRegistry(initial_pointer(self.epoch,self.root))
        self.db.control_journal_state.replace_one({'_id':ANCHOR},{'_id':ANCHOR,'phase':'ready','epoch':self.epoch,
            'root_sha256':self.root,'head_sha256':self.root,'next_sequence':1,
            'registry_pointer':self.registry.value,'epoch_started_at':self.clock})
        self.env={'PDW_CONTROL_JOURNAL_ENABLED':'1','PDW_CONTROL_ROTATION_MODE':'automatic','PDW_CONTROL_AUTOMATION_ENABLED':'1',
            'PDW_CONTROL_EPOCH':self.epoch,'PDW_CONTROL_ROOT_SHA256':self.root}

    def send(self,blob):
        self.upload_count+=1;record=journal.open_record(blob,self.key,self.source,clock=self.clock)
        self.histories.setdefault(record['epoch'],[]).append(blob);digest=journal.fingerprint(blob)
        return {'upload_acknowledged':True,'sha256':digest,'bytes':len(blob),
                'file_name':'controls/'+record['epoch']+'/'+digest+'.pdwcontrol'}

    def load(self,epoch,root):return {'provider_listing_completed':True,'records':list(self.histories.get(epoch,[]))}

    def runner(self,upload=None):
        anchor=self.db.control_journal_state.find_one({'_id':ANCHOR})
        lease=MaintenanceLease(self.db,name='control_journal')
        return AutomaticRotation(key=self.key,source_id=self.source,epoch=anchor['epoch'],root_sha256=anchor['root_sha256'],
            lease=lease,fence=MongoControlFence(self.db,lease),registry=self.registry,read_history=self.load,
            upload=upload or self.send,clock=lambda:self.clock)

    def test_daily_rotation_updates_registry_and_allows_later_guarded_changes_with_fixed_genesis(self):
        self.clock+=ROTATE_SECONDS
        self.assertTrue(self.runner().run_automatic()['rotated'])
        anchor=self.db.control_journal_state.find_one({'_id':ANCHOR})
        self.assertEqual(anchor['registry_pointer'],self.registry.value);self.assertEqual(self.registry.value['generation'],1)
        with patch('backend.app.control_registry.from_environ',return_value=self.registry):
            assert_session_policy(self.db,self.user['_id'],self.env)
            with self.assertRaises(StorageError):assert_session_policy(self.db,self.user['_id'],{**self.env,'PDW_CONTROL_ROTATION_MODE':'manual'})
        lease=MaintenanceLease(self.db,name='control_journal')
        coordinator=ControlChange(key=self.key,source_id=self.source,epoch=anchor['epoch'],root_sha256=anchor['root_sha256'],
            lease=lease,fence=MongoControlFence(self.db,lease),clock=lambda:self.clock,
            read_history=lambda:self.load(anchor['epoch'],anchor['root_sha256']),upload=self.send,
            admit=ControlBudget(self.db,clock=lambda:self.clock).change)
        def mutate(session):
            outcome=self.mutate(session)
            if outcome.applied:self.db.decisions.update_one({'_id':self.workspace['_id']},
                {'$set':{'deleted_at':self.marker['deleted_at']}},session=session)
            return outcome
        coordinator.run(self.intent,mutate,self.verify)
        state=journal.inspect_history(self.histories[anchor['epoch']],self.key,self.source,anchor['root_sha256'],clock=self.clock)
        self.assertEqual(state['deletion_ledger'],[self.marker]);self.assertEqual(state['next_sequence'],3)
        self.assertFalse(self.runner().run_automatic()['rotated'])
        self.clock+=ROTATE_SECONDS
        self.assertTrue(self.runner().run_automatic()['rotated'])
        self.assertEqual(self.registry.value['generation'],2)

    def test_publication_response_loss_resumes_same_candidate_after_restart_without_duplicate_upload(self):
        self.clock+=ROTATE_SECONDS
        def lost():raise RuntimeError('Fictional registry acknowledgement lost.')
        self.registry.after_publish=lost
        with self.assertRaises(ControlChangeError):self.runner().run_automatic()
        self.assertEqual(self.db.control_journal_state.find_one({'_id':ANCHOR})['phase'],'auto_rotating')
        with patch('backend.app.control_registry.from_environ',return_value=self.registry):
            # Policy is unchanged during this known fenced epoch handover;
            # reads stay available while lifecycle mutations remain blocked.
            assert_session_policy(self.db,self.user['_id'],self.env)
        with self.assertRaises(ControlChangeError):self.coordinator().current_state()
        self.registry.after_publish=None
        self.assertTrue(self.runner().run_automatic()['rotated'])
        self.assertEqual(self.registry.publications,1);self.assertEqual(self.upload_count,1)

    def test_failed_upload_retries_are_bounded_identical_and_never_change_source_users(self):
        self.clock+=ROTATE_SECONDS;attempts=[];before=self.db.users.find_one({'_id':self.user['_id']})
        def failed(blob):attempts.append(blob);raise RuntimeError('Fictional provider offline.')
        for _ in range(MAX_UPLOAD_ATTEMPTS+1):
            with self.assertRaises(ControlChangeError):self.runner(failed).run_automatic()
        self.assertEqual(len(attempts),MAX_UPLOAD_ATTEMPTS);self.assertEqual(len(set(attempts)),1)
        self.assertEqual(self.registry.publications,0);self.assertEqual(self.db.users.find_one({'_id':self.user['_id']}),before)

    def test_untracked_source_or_independent_registry_drift_cannot_replace_ready_epoch(self):
        self.clock+=ROTATE_SECONDS;old=self.db.control_journal_state.find_one({'_id':ANCHOR})
        self.db.users.insert_one({'_id':'untracked','state':'active'})
        with self.assertRaises(ControlChangeError):self.runner().run_automatic()
        self.assertEqual(self.upload_count,0);self.assertEqual(self.db.control_journal_state.find_one({'_id':ANCHOR}),old)
        self.db.users.delete_one({'_id':'untracked'})
        self.registry.value=next_pointer(self.registry.value,'e'*32,'f'*64,'a'*64,1)
        with self.assertRaises(ControlChangeError):self.runner().run_automatic()
        self.assertEqual(self.db.control_journal_state.find_one({'_id':ANCHOR}),old)

    def test_initial_automatic_activation_resumes_registered_genesis_without_changing_source(self):
        self.db.control_journal_state.delete_one({'_id':ANCHOR});self.registry.value=None
        lease=MaintenanceLease(self.db,name='control_journal')
        kwargs={'key':self.key,'source_id':self.source,'lease':lease,'fence':MongoControlFence(self.db,lease),
            'upload':self.send,'read_history':self.load,'clock':lambda:self.clock}
        bootstrap=ControlBootstrap(**kwargs);pins=bootstrap.prepare(STOPPED_CONFIRMATION);bootstrap.deliver()
        setup=AutomaticBootstrap(registry=self.registry,**kwargs)
        def lost():raise RuntimeError('Fictional accepted response lost.')
        self.registry.after_publish=lost
        with self.assertRaises(ControlChangeError):setup.activate_registered(pins['epoch'],pins['root_sha256'],STOPPED_CONFIRMATION)
        self.assertEqual(self.db.control_journal_state.find_one({'_id':ANCHOR})['phase'],'auto_initializing')
        self.registry.after_publish=None
        self.assertTrue(setup.activate_registered(pins['epoch'],pins['root_sha256'],STOPPED_CONFIRMATION)['journal_ready'])
        self.assertEqual(self.registry.publications,1);self.assertEqual(self.db.users.find_one({'_id':self.user['_id']}),self.user)

    def test_mixed_budget_counters_and_concurrent_last_change_have_a_single_winner(self):
        budget=ControlBudget(self.db);budget.inspection(5);budget.change()
        self.assertFalse(budget.attention_required())
        # Existing inspection counters must not prevent creating the independent
        # changes counter; then a single remaining slot cannot be overspent.
        with patch('backend.app.control_budget.MAX_CHANGES',2):
            def claim():
                try:ControlBudget(self.db).change();return True
                except ControlChangeError:return False
            with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(lambda _:claim(),range(2)))
            self.assertEqual(sum(results),1);self.assertTrue(budget.attention_required())
        row=self.db.control_network_budget.find_one({})
        self.assertEqual(row['changes'],2);self.assertEqual(row['inspections'],1);self.assertEqual(row['version_units'],5)


if __name__=='__main__':unittest.main()

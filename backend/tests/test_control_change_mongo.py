"""Opt-in replica-set transaction tests, fixed loopback only, fictional records."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import os
import errno
import socket
import threading
import time
import unittest
from uuid import uuid4

from pymongo import MongoClient

from backend.app import backup_controls as controls,control_journal as journal
from backend.app.control_change import ControlChange,ControlChangeError,MutationResult
from backend.app.control_fence import ANCHOR,MongoControlFence
from backend.app.maintenance_lease import MaintenanceLease

URI='mongodb://127.0.0.1:27018/?replicaSet=pdw-control-test&directConnection=true'


class MongoControlFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Fail fast in restricted agent environments instead of repeating the
        # same selection timeout for every fixture. Refused/unready servers
        # still fail; only an explicit OS permission denial is skipped.
        with socket.socket() as connection:
            connection.settimeout(1)
            if connection.connect_ex(('127.0.0.1',27018)) in (errno.EPERM,errno.EACCES):
                raise unittest.SkipTest('This environment blocks the isolated loopback test port; run in the owner Terminal.')

    def setUp(self):
        self.client=MongoClient(URI,serverSelectionTimeoutMS=5000,timeoutMS=10_000)
        self.client.admin.command('ping')
        self.fixture=uuid4().hex;self.db=self.client['pdw_control_test_'+self.fixture]
        if self.db.list_collection_names():raise RuntimeError('Fictional control fixture collision.')
        self.db.create_collection('fixture_manifest')
        self.db.fixture_manifest.insert_one({'_id':self.fixture})
        self.addCleanup(self.cleanup_fixture)
        for name in ('users','decisions','deletion_ledger','maintenance_locks','control_journal_state'):
            self.db.create_collection(name)
        self.key=b'k'*32;self.source='fictional-control-transactions';self.stamp=time.time()
        self.user={'_id':'fictional-owner','state':'active'}
        self.workspace={'_id':'fictional-owner:fictional-work','owner_id':'fictional-owner',
                        'id':'fictional-work','revision':1,'state':{'fictional':True}}
        self.marker={'_id':'workspace:fictional-owner:fictional-work','kind':'workspace',
                     'owner_id':'fictional-owner','decision_id':'fictional-work','deleted_at':'2026-11-01T00:00:00Z'}
        self.db.users.insert_one(deepcopy(self.user));self.db.decisions.insert_one(deepcopy(self.workspace))
        checkpoint=controls.seal_controls([self.user],[],self.key,self.source,clock=self.stamp)
        self.log=[journal.baseline(checkpoint,self.key,self.source,clock=self.stamp)]
        self.root=journal.fingerprint(self.log[0]);self.epoch=journal.open_record(self.log[0],self.key,self.source)['epoch']
        self.db.control_journal_state.insert_one({'_id':ANCHOR,'epoch':self.epoch,'root_sha256':self.root,
            'head_sha256':self.root,'next_sequence':1,'phase':'ready'})

    def cleanup_fixture(self):
        try:
            if self.db.fixture_manifest.find_one({'_id':self.fixture}):self.client.drop_database(self.db.name)
            else:raise RuntimeError('Fictional fixture ownership was not confirmed for cleanup.')
        finally:self.client.close()

    def upload(self,blob):
        self.log.append(blob);digest=journal.fingerprint(blob)
        return {'upload_acknowledged':True,'sha256':digest,'bytes':len(blob),
                'file_name':'controls/'+self.epoch+'/'+digest+'.pdwcontrol'}

    def coordinator(self,upload=None):
        lease=MaintenanceLease(self.db,name='control_journal')
        fence=MongoControlFence(self.db,lease)
        return ControlChange(key=self.key,source_id=self.source,epoch=self.epoch,root_sha256=self.root,
            lease=lease,fence=fence,read_history=lambda:{'provider_listing_completed':True,'records':list(self.log)},
            upload=self.upload if upload is None else upload,clock=time.time)

    def intent(self,state):
        return {'operation_id':uuid4().hex,'operation':'workspace_delete','owner_id':self.user['_id'],
                'decision_id':'fictional-work','before':self.user,'after':self.user,'markers':[self.marker]}

    def mutate(self,session):
        result=self.db.decisions.update_one({'_id':self.workspace['_id'],'revision':1,'deleted':{'$ne':True}},
            {'$set':{'deleted':True},'$unset':{'state':''}},session=session)
        if result.matched_count:
            self.db.deletion_ledger.insert_one(deepcopy(self.marker),session=session)
        return MutationResult(bool(result.matched_count),'fictional-result')

    def verify(self,session,intent,applied):
        row=self.db.decisions.find_one({'_id':self.workspace['_id']},session=session)
        marker=self.db.deletion_ledger.find_one({'_id':self.marker['_id']},session=session)
        if not applied:return row==self.workspace and marker is None
        return row.get('deleted') is True and 'state' not in row and marker==self.marker

@unittest.skipUnless(os.environ.get('PDW_TEST_CONTROL_MONGO')=='1',
                     'Set PDW_TEST_CONTROL_MONGO=1 for the isolated loopback replica-set exercise.')
class MongoControlChangeTests(MongoControlFixture):
    def test_confirmed_local_transaction_and_remote_commit_advance_anchor_once(self):
        result=self.coordinator().run(self.intent,self.mutate,self.verify)
        self.assertEqual(result,'fictional-result')
        state=journal.inspect_history(self.log,self.key,self.source,self.root)
        self.assertEqual(state['deletion_ledger'],[self.marker]);self.assertIsNone(state['unresolved_intent'])
        anchor=self.db.control_journal_state.find_one({'_id':ANCHOR})
        self.assertEqual(anchor['phase'],'ready');self.assertEqual(anchor['next_sequence'],3)
        self.assertEqual(anchor['head_sha256'],journal.fingerprint(self.log[-1]))

    def test_failed_verifier_rolls_back_local_writes_but_preserves_unresolved_remote_intent(self):
        with self.assertRaises(ControlChangeError):self.coordinator().run(self.intent,self.mutate,lambda *args:False)
        self.assertEqual(self.db.decisions.find_one({'_id':self.workspace['_id']}),self.workspace)
        self.assertEqual(self.db.deletion_ledger.count_documents({}),0)
        self.assertEqual(self.db.control_journal_state.find_one({'_id':ANCHOR})['phase'],'prepared')
        state=journal.inspect_history(self.log,self.key,self.source,self.root)
        self.assertIsNotNone(state['unresolved_intent']);self.assertFalse(state['offline_restore_authorized'])

    def test_definite_revision_miss_can_abort_without_modifying_workspace(self):
        def no_effect(session):
            result=self.db.decisions.update_one({'_id':self.workspace['_id'],'revision':999},
                                               {'$set':{'deleted':True}},session=session)
            return MutationResult(bool(result.matched_count),'unchanged')
        self.assertEqual(self.coordinator().run(self.intent,no_effect,self.verify),'unchanged')
        self.assertEqual(self.db.decisions.find_one({'_id':self.workspace['_id']}),self.workspace)
        self.assertEqual(journal.open_record(self.log[-1],self.key,self.source)['kind'],'abort')
        self.assertEqual(self.db.control_journal_state.find_one({'_id':ANCHOR})['phase'],'ready')

    def test_lease_replacement_before_transaction_prevents_every_local_write(self):
        coordinator=self.coordinator();original=coordinator.fence.apply
        def replaced(*args):
            self.db.maintenance_locks.update_one({'_id':'control_journal'},
                                                {'$set':{'owner':'replacement','lease_until':time.time()+180}})
            return original(*args)
        coordinator.fence.apply=replaced
        with self.assertRaises(ControlChangeError):coordinator.run(self.intent,self.mutate,self.verify)
        self.assertEqual(self.db.decisions.find_one({'_id':self.workspace['_id']}),self.workspace)
        self.assertEqual(self.db.maintenance_locks.find_one({'_id':'control_journal'})['owner'],'replacement')

    def test_two_simultaneous_coordinators_have_one_winner_and_one_upload_pair(self):
        entered=threading.Event();release=threading.Event()
        def held_upload(blob):
            if len(self.log)==1:
                entered.set()
                if not release.wait(5):raise RuntimeError('Fictional concurrency latch timeout.')
            return self.upload(blob)
        with ThreadPoolExecutor(max_workers=2) as pool:
            first=pool.submit(self.coordinator(held_upload).run,self.intent,self.mutate,self.verify)
            self.assertTrue(entered.wait(5))
            try:
                with self.assertRaises(ControlChangeError):self.coordinator().run(self.intent,self.mutate,self.verify)
            finally:release.set()
            self.assertEqual(first.result(timeout=10),'fictional-result')
        self.assertEqual(len(self.log),3);self.assertEqual(self.db.deletion_ledger.count_documents({}),1)


@unittest.skipUnless(os.environ.get('PDW_TEST_CONTROL_MONGO')=='1',
                     'Set PDW_TEST_CONTROL_MONGO=1 for the isolated loopback replica-set exercise.')
class MongoControlReconciliationTests(MongoControlFixture):
    def test_accepted_prepare_before_reservation_aborts_only_after_unchanged_source_proof(self):
        def uncertain(blob):
            self.upload(blob)
            raise RuntimeError('Fictional lost acknowledgement.')
        with self.assertRaises(ControlChangeError):self.coordinator(uncertain).run(self.intent,self.mutate,self.verify)
        self.assertEqual(self.db.control_journal_state.find_one({'_id':ANCHOR})['phase'],'ready')
        result=self.coordinator().reconcile(self.verify)
        self.assertEqual(result['outcome'],'abort');self.assertFalse(result['offline_restore_authorized'])
        self.assertEqual(self.db.decisions.find_one({'_id':self.workspace['_id']}),self.workspace)
        self.assertEqual(self.db.deletion_ledger.count_documents({}),0)
        self.assertEqual(self.db.control_journal_state.find_one({'_id':ANCHOR})['phase'],'ready')

    def test_rolled_back_transaction_reconciles_without_replaying_workspace_deletion(self):
        with self.assertRaises(ControlChangeError):self.coordinator().run(self.intent,self.mutate,lambda *args:False)
        self.assertEqual(self.coordinator().reconcile(self.verify)['outcome'],'abort')
        self.assertEqual(self.db.decisions.find_one({'_id':self.workspace['_id']}),self.workspace)
        self.assertEqual(journal.open_record(self.log[-1],self.key,self.source)['kind'],'abort')

    def test_accepted_commit_is_reused_without_duplicate_upload_or_business_mutation(self):
        def uncertain(blob):
            receipt=self.upload(blob)
            if len(self.log)==3:raise RuntimeError('Fictional lost commit acknowledgement.')
            return receipt
        with self.assertRaises(ControlChangeError):self.coordinator(uncertain).run(self.intent,self.mutate,self.verify)
        self.assertEqual(self.db.control_journal_state.find_one({'_id':ANCHOR})['phase'],'applied')
        original=self.db.decisions.find_one({'_id':self.workspace['_id']})
        self.assertEqual(self.coordinator().reconcile(self.verify)['outcome'],'commit')
        self.assertEqual(len(self.log),3)
        self.assertEqual(self.db.decisions.find_one({'_id':self.workspace['_id']}),original)
        self.assertEqual(self.db.deletion_ledger.count_documents({}),1)
        self.assertFalse(self.coordinator().reconcile(self.verify)['reconciled'])

    def test_contradictory_source_or_replaced_lease_cannot_clear_interruption(self):
        with self.assertRaises(ControlChangeError):self.coordinator().run(self.intent,self.mutate,lambda *args:False)
        # Deliberately inconsistent fixture: no source-effect inference from
        # an intent is permitted, even though the current row is deleted.
        self.db.decisions.update_one({'_id':self.workspace['_id']},{'$set':{'deleted':True}})
        with self.assertRaises(ControlChangeError):self.coordinator().reconcile(self.verify)
        self.assertEqual(len(self.log),2)
        self.assertEqual(self.db.control_journal_state.find_one({'_id':ANCHOR})['phase'],'prepared')
        coordinator=self.coordinator();original=coordinator.fence.confirm_reconciliation
        def replaced(*args):
            self.db.maintenance_locks.update_one({'_id':'control_journal'},
                {'$set':{'owner':'replacement','lease_until':time.time()+180}})
            return original(*args)
        coordinator.fence.confirm_reconciliation=replaced
        with self.assertRaises(ControlChangeError):coordinator.reconcile(lambda *args:True)
        self.assertEqual(len(self.log),2)
        self.assertEqual(self.db.control_journal_state.find_one({'_id':ANCHOR})['phase'],'prepared')


if __name__=='__main__':unittest.main()

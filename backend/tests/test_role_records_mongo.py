"""Opt-in role lifecycle tests in one dedicated loopback replica set.

Root runs the server and opts in. Every test owns a fresh marker-checked database.
"""
from copy import deepcopy
import os
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from bson import ObjectId
from pymongo import MongoClient
from pymongo.errors import OperationFailure
from pymongo.read_concern import ReadConcern
from pymongo.write_concern import WriteConcern

from backend.app import role_records as R, control_hooks
from backend.app.lifecycle import AccountLifecycle, RECOVERY_SECONDS
from backend.tests.test_role_records import actor

ROLE_URI = 'mongodb://127.0.0.1:27073/?replicaSet=purchie-role-lifecycle&directConnection=true'


class RoleMongoFixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.environ.get('PDW_TEST_ROLE_MONGO') != '1':
            raise unittest.SkipTest('Set PDW_TEST_ROLE_MONGO=1 for the dedicated role replica-set trial.')

    def setUp(self):
        self.client = MongoClient(ROLE_URI, serverSelectionTimeoutMS=5000, timeoutMS=15_000)
        self.addCleanup(self.client.close)
        self.client.admin.command('ping')
        self.fixture = uuid4().hex
        self.db = self.client['pdw_role_trial_'+self.fixture]
        if self.db.list_collection_names():
            raise RuntimeError('Fictional role fixture collision.')
        self.db.create_collection('fixture_manifest')
        self.db.fixture_manifest.insert_one({'_id':self.fixture, 'kind':'role-lifecycle-trial'})
        self.addCleanup(self.cleanup_fixture)
        for name in (*R.COLLECTIONS, 'users', 'decisions', 'snapshots', 'deletion_ledger',
                     'import_receipts', 'import_limits', 'app_sessions', 'maintenance_locks', 'control_journal_state'):
            self.db.create_collection(name)
        self.db.evidence_records_v3.create_index([('partition',1),('record_id',1)],unique=True)

    def cleanup_fixture(self):
        if not self.db.name.startswith('pdw_role_trial_') or self.db.name != 'pdw_role_trial_'+self.fixture:
            raise RuntimeError('Fictional role database cleanup target changed.')
        if self.db.fixture_manifest.find_one({'_id':self.fixture, 'kind':'role-lifecycle-trial'}) is None:
            raise RuntimeError('Fictional role fixture ownership was not confirmed for cleanup.')
        self.client.drop_database(self.db.name)

    def seed_roles(self, rows):
        if any(self.db[name].count_documents({}) for name in R.COLLECTIONS):
            raise RuntimeError('Role fixture already seeded.')
        encoded = R.encode_graphs({R.APPLICATION_PARTITION:deepcopy(rows)})
        for name, documents in encoded.items():
            if name == 'evidence_records_v3':
                documents = [{**doc,'_id':ObjectId()} for doc in documents]
            if documents:
                self.db[name].insert_many(documents)

    def role_collections(self):
        return {name:list(self.db[name].find({})) for name in R.COLLECTIONS}

    def read_roles(self):
        return R.graphs(self.role_collections()).get(R.APPLICATION_PARTITION, [])

    def pending_user(self, owner='owner-a', requested=1000):
        row = dict(_id=owner,state='pending_deletion',subject='fictional|'+owner,
                   deletion_id='fictional-'+owner,delete_requested_at=requested,
                   delete_after=requested+RECOVERY_SECONDS,lifecycle_version='fictional-life',
                   email='fictional@example.invalid',email_verified=True)
        self.db.users.insert_one(deepcopy(row))
        return row


class RoleRecordsMongoTests(RoleMongoFixture):
    def test_role_retirement_owner_isolation_and_idempotence_preserve_object_ids(self):
        self.seed_roles([actor(),actor('owner-b')]);before=self.role_collections()
        R.cleanup_database(self.db,'owner-a')
        rows=self.read_roles();self.assertIsNone(rows[0]['owner_id'])
        self.assertEqual(actor('owner-b'),rows[1]);self.assertEqual(2,rows[0]['payload']['generation'])
        after=self.role_collections();self.assertEqual(1,after['evidence_heads_v3'][0]['generation'])
        self.assertEqual([d['_id'] for d in before['evidence_records_v3']], [d['_id'] for d in after['evidence_records_v3']])
        R.cleanup_database(self.db,'owner-a');self.assertEqual(after,self.role_collections())
        self.assertFalse(R.private_records_exist(self.db,'owner-a'))
        self.assertTrue(R.private_records_exist(self.db,'owner-b'))

    def test_caller_transaction_rolls_back_manifest_and_role_on_exception(self):
        self.seed_roles([actor()]);before=self.role_collections()
        with self.assertRaisesRegex(RuntimeError,'fictional rollback'):
            with self.client.start_session() as session:
                with session.start_transaction(read_concern=ReadConcern('snapshot'),write_concern=WriteConcern('majority')):
                    R.cleanup_database(self.db,'owner-a',session=session)
                    self.assertFalse(R.private_records_exist(self.db,'owner-a',session=session))
                    raise RuntimeError('fictional rollback')
        self.assertEqual(before,self.role_collections())

    def test_stale_snapshot_cas_cannot_commit_over_newer_head(self):
        self.seed_roles([actor()]);before=self.role_collections()
        with self.client.start_session() as session:
            session.start_transaction(read_concern=ReadConcern('snapshot'),write_concern=WriteConcern('majority'))
            R.assert_supported_database(self.db,session=session)
            # A valid concurrent head advance creates a conflicting generation.
            self.db.evidence_heads_v3.update_one({'_id':R.APPLICATION_PARTITION},{'$inc':{'generation':1}})
            with self.assertRaises((OperationFailure,R.RoleRecordError)):
                R.cleanup_database(self.db,'owner-a',session=session)
                session.commit_transaction()
            if session.in_transaction:session.abort_transaction()
        after=self.role_collections()
        self.assertEqual(before['evidence_records_v3'],after['evidence_records_v3'])
        self.assertEqual(1,after['evidence_heads_v3'][0]['generation'])

    def test_direct_provider_failure_keeps_roles_retired_and_backup_deadline_stable(self):
        self.seed_roles([actor(),actor('owner-b')]);user=self.pending_user();calls=[]
        service=AccountLifecycle(self.db)
        def failed(subject):
            calls.append(subject)
            self.assertFalse(R.private_records_exist(self.db,'owner-a'))
            raise RuntimeError('fictional provider unavailable')
        with patch.object(control_hooks,'configured_controls',return_value=None):
            result=service.purge_due(failed,clock=user['delete_after'])
            self.assertEqual({'completed':0,'retry_pending':1},result)
            marker=self.db.deletion_ledger.find_one({'_id':'account:owner-a'})
            self.assertNotIn('completed_at',marker)
            self.assertEqual('purging',self.db.users.find_one({'_id':'owner-a'})['state'])
            rows=self.read_roles();self.assertIsNone(rows[0]['owner_id']);self.assertEqual(actor('owner-b'),rows[1])
            result=service.purge_due(calls.append,clock=user['delete_after']+61)
        self.assertEqual({'completed':1,'retry_pending':0},result)
        self.assertEqual(rows,self.read_roles())
        self.assertEqual(marker['backup_removal_due'],self.db.deletion_ledger.find_one({'_id':'account:owner-a'})['backup_removal_due'])
        self.assertEqual(2,len(calls));self.assertEqual('deleted',self.db.users.find_one({'_id':'owner-a'})['state'])

    def test_unknown_graph_keeps_direct_purge_retryable_and_never_calls_provider(self):
        self.seed_roles([actor()]);user=self.pending_user();provider=[]
        row=actor();row['kind']='future_private_record'
        self.db.evidence_records_v3.update_one({}, {'$set':{'body':R.finite(row).decode()}})
        self.db.evidence_heads_v3.update_one({}, {'$set':{'digest':R.sha([row])}})
        self._assert_unsupported_purge(user,provider)

    def test_orphan_graph_keeps_direct_purge_retryable_and_never_calls_provider(self):
        self.seed_roles([actor()]);user=self.pending_user();provider=[]
        self.db.evidence_heads_v3.delete_many({})
        self._assert_unsupported_purge(user,provider)

    def test_unsupported_graph_blocks_workspace_deletion_before_suppression(self):
        from backend.app.repositories import MongoRepository
        self.seed_roles([actor()]);row=actor();row['kind']='future_private_record'
        self.db.evidence_records_v3.update_one({}, {'$set':{'body':R.finite(row).decode()}})
        self.db.evidence_heads_v3.update_one({}, {'$set':{'digest':R.sha([row])}})
        workspace=dict(_id='owner-a:work',id='work',owner_id='owner-a',revision=1,state={'fictional':True})
        self.db.decisions.insert_one(deepcopy(workspace))
        with patch.object(control_hooks,'configured_controls',return_value=None):
            with self.assertRaises(R.RoleRecordError):MongoRepository(self.db).delete('owner-a','work',1)
        self.assertEqual(workspace,self.db.decisions.find_one({'_id':workspace['_id']}))
        self.assertEqual(0,self.db.deletion_ledger.count_documents({}))

    def _assert_unsupported_purge(self,user,provider):
        before=self.role_collections()
        with patch.object(control_hooks,'configured_controls',return_value=None):
            result=AccountLifecycle(self.db).purge_due(provider.append,clock=user['delete_after'])
        self.assertEqual({'completed':0,'retry_pending':1},result);self.assertEqual([],provider)
        self.assertEqual(before,self.role_collections())
        self.assertEqual('purging',self.db.users.find_one({'_id':'owner-a'})['state'])
        marker=self.db.deletion_ledger.find_one({'_id':'account:owner-a'})
        self.assertNotIn('active_purged_at',marker);self.assertNotIn('completed_at',marker)


class RoleControlledMongoTests(RoleMongoFixture):
    def setUp(self):
        super().setUp()
        from backend.app import backup_controls as controls,control_journal as journal
        from backend.app.control_fence import ANCHOR
        self.controls,self.journal=controls,journal
        self.clock=time.time();self.user=self.pending_user(requested=self.clock-RECOVERY_SECONDS)
        self.seed_roles([actor(),actor('owner-b')])
        self.key=b'k'*32;self.source='fictional-role-controls'
        checkpoint=controls.seal_controls([controls.project_user(self.user)],[],self.key,self.source,clock=self.clock)
        self.log=[journal.baseline(checkpoint,self.key,self.source,clock=self.clock)]
        self.root=journal.fingerprint(self.log[0]);self.epoch=journal.open_record(self.log[0],self.key,self.source)['epoch']
        self.db.control_journal_state.insert_one({'_id':ANCHOR,'epoch':self.epoch,'root_sha256':self.root,
            'head_sha256':self.root,'next_sequence':1,'phase':'ready'})
        self.service=control_hooks.JournaledControls(self.db,self.coordinator)

    def upload(self,blob):
        self.log.append(blob);digest=self.journal.fingerprint(blob)
        return dict(upload_acknowledged=True,sha256=digest,bytes=len(blob),
                    file_name='controls/'+self.epoch+'/'+digest+'.pdwcontrol')

    def coordinator(self,upload=None):
        from backend.app.control_change import ControlChange
        from backend.app.control_fence import MongoControlFence
        from backend.app.maintenance_lease import MaintenanceLease
        lease=MaintenanceLease(self.db,name='control_journal')
        return ControlChange(key=self.key,source_id=self.source,epoch=self.epoch,root_sha256=self.root,
            lease=lease,fence=MongoControlFence(self.db,lease),clock=time.time,
            read_history=lambda:{'provider_listing_completed':True,'records':list(self.log)},
            upload=self.upload if upload is None else upload)

    def test_controlled_provider_retry_and_reconciliation_verify_retirement(self):
        def failed(subject):raise RuntimeError('fictional provider unavailable')
        first=self.service.purge_due(failed,clock=self.clock)
        self.assertEqual({'completed':0,'retry_pending':1},first)
        self.assertFalse(R.private_records_exist(self.db,'owner-a'))
        marker=self.db.deletion_ledger.find_one({'_id':'account:owner-a'})
        rows=self.read_roles()
        second=self.service.purge_due(lambda subject:None,clock=self.clock+61)
        self.assertEqual({'completed':1,'retry_pending':0},second);self.assertEqual(rows,self.read_roles())
        self.assertEqual(marker['backup_removal_due'],self.db.deletion_ledger.find_one({'_id':'account:owner-a'})['backup_removal_due'])
        self.assertFalse(self.service.reconcile()['reconciled'])

    def test_controlled_future_graph_rolls_back_purge_and_withholds_provider(self):
        from backend.app.control_fence import ANCHOR
        row=actor();row['kind']='future_private_record'
        self.db.evidence_records_v3.update_one({'record_id':row['id']},{'$set':{'body':R.finite(row).decode()}})
        self.db.evidence_heads_v3.update_one({}, {'$set':{'digest':R.sha([row,actor('owner-b')])}})
        before=self.role_collections();provider=[]
        result=self.service.purge_due(provider.append,clock=self.clock)
        self.assertEqual({'completed':0,'retry_pending':1},result);self.assertEqual([],provider)
        self.assertEqual('pending_deletion',self.db.users.find_one({'_id':'owner-a'})['state'])
        self.assertEqual(0,self.db.deletion_ledger.count_documents({}));self.assertEqual(before,self.role_collections())
        self.assertEqual('prepared',self.db.control_journal_state.find_one({'_id':ANCHOR})['phase'])

    def test_controlled_immediate_verifier_refuses_incomplete_role_cleanup(self):
        from backend.app.control_fence import ANCHOR
        before=self.role_collections();provider=[]
        with patch.object(R,'cleanup_database',return_value=None):
            result=self.service.purge_due(provider.append,clock=self.clock)
        self.assertEqual({'completed':0,'retry_pending':1},result);self.assertEqual([],provider)
        self.assertEqual(before,self.role_collections())
        self.assertEqual('pending_deletion',self.db.users.find_one({'_id':'owner-a'})['state'])
        self.assertEqual(0,self.db.deletion_ledger.count_documents({}))
        self.assertEqual('prepared',self.db.control_journal_state.find_one({'_id':ANCHOR})['phase'])

    def test_restart_reconciliation_refuses_owned_role_reintroduced_after_applied_purge(self):
        from backend.app.control_fence import ANCHOR
        from backend.app.workspaces import StorageError
        def uncertain(blob):
            result=self.upload(blob)
            if self.journal.open_record(blob,self.key,self.source)['kind']=='commit':
                raise RuntimeError('fictional lost commit acknowledgment')
            return result
        self.service=control_hooks.JournaledControls(self.db,lambda:self.coordinator(uncertain))
        self.assertEqual(1,self.service.purge_due(lambda subject:None,clock=self.clock)['retry_pending'])
        self.assertEqual('applied',self.db.control_journal_state.find_one({'_id':ANCHOR})['phase'])
        original=actor();self.db.evidence_records_v3.update_one({'record_id':original['id']}, {'$set':{'body':R.finite(original).decode()}})
        rows=[original,actor('owner-b')]
        self.db.evidence_heads_v3.update_one({}, {'$set':{'digest':R.sha(rows)},'$inc':{'generation':1}})
        self.service=control_hooks.JournaledControls(self.db,self.coordinator)
        with self.assertRaises(StorageError):self.service.reconcile()
        self.assertEqual('applied',self.db.control_journal_state.find_one({'_id':ANCHOR})['phase'])


if __name__=='__main__':unittest.main()

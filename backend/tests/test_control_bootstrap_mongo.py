"""Opt-in initial staging setup in random, fictional local databases only."""
from copy import deepcopy
import os
import time
import unittest

from backend.tests.test_control_change_mongo import MongoControlFixture
from backend.app import control_journal as journal
from backend.app.control_bootstrap import ControlBootstrap,STOPPED_CONFIRMATION
from backend.app.control_change import ControlChangeError
from backend.app.control_fence import ANCHOR,MongoControlFence
from backend.app.maintenance_lease import MaintenanceLease
from backend.app.control_hooks import assert_session_policy
from backend.app.workspaces import StorageError


@unittest.skipUnless(os.environ.get('PDW_TEST_CONTROL_MONGO')=='1',
                     'Set PDW_TEST_CONTROL_MONGO=1 for fictional initial control setup.')
class MongoControlBootstrapTests(MongoControlFixture):
    def setUp(self):
        super().setUp();self.db.control_journal_state.delete_one({'_id':ANCHOR});self.log=[]
        lease=MaintenanceLease(self.db,name='control_journal');self.fence=MongoControlFence(self.db,lease)
        def upload(blob):
            self.log.append(blob);record=journal.open_record(blob,self.key,self.source)
            digest=journal.fingerprint(blob)
            return {'upload_acknowledged':True,'sha256':digest,'bytes':len(blob),
                    'file_name':'controls/'+record['epoch']+'/'+digest+'.pdwcontrol'}
        self.good_upload=upload
        self.setup=ControlBootstrap(key=self.key,source_id=self.source,lease=lease,fence=self.fence,
            upload=upload,read_history=lambda *args:{'provider_listing_completed':True,'records':list(self.log)},clock=time.time)

    def test_atomic_snapshot_and_verified_baseline_remain_staged_without_live_access(self):
        original=self.db.users.find_one({'_id':self.user['_id']})
        pins=self.setup.prepare(STOPPED_CONFIRMATION)
        self.assertEqual(self.fence.read_anchor()['phase'],'bootstrap_pending')
        self.assertEqual(self.setup.deliver()['root_sha256'],pins['root_sha256'])
        self.assertEqual(self.fence.read_anchor()['phase'],'staged')
        self.assertFalse(self.setup.inspect()['live_access_enabled'])
        self.assertEqual(self.db.users.find_one({'_id':self.user['_id']}),original)
        self.assertEqual(self.db.decisions.find_one({'_id':self.workspace['_id']}),self.workspace)

    def test_accepted_upload_is_inspected_without_second_upload_and_candidate_cannot_be_replaced(self):
        self.setup.prepare(STOPPED_CONFIRMATION);anchor=deepcopy(self.fence.read_anchor())
        with self.assertRaises(ControlChangeError):self.setup.prepare(STOPPED_CONFIRMATION)
        self.assertEqual(self.fence.read_anchor(),anchor)
        def uncertain(blob):self.good_upload(blob);raise RuntimeError('Fictional lost acknowledgement.')
        self.setup.upload=uncertain
        with self.assertRaises(ControlChangeError):self.setup.deliver()
        with self.assertRaises(ControlChangeError):self.setup.deliver()
        self.assertEqual(len(self.log),1)
        self.assertTrue(self.setup.inspect()['baseline_verified'])

    def test_source_drift_and_invalid_capture_stay_blocked_without_business_changes(self):
        # An invalid source row rolls back the initial anchor insertion too.
        self.db.users.insert_one({'_id':'malformed','state':'unexpected'})
        with self.assertRaises(ControlChangeError):self.setup.prepare(STOPPED_CONFIRMATION)
        self.assertIsNone(self.fence.read_anchor());self.assertEqual(self.log,[])
        self.db.users.delete_one({'_id':'malformed'})
        self.setup.prepare(STOPPED_CONFIRMATION)
        self.db.users.insert_one({'_id':'later','state':'active'})
        with self.assertRaises(ControlChangeError):self.setup.deliver()
        self.assertEqual(self.fence.read_anchor()['phase'],'bootstrap_pending')
        self.assertIsNotNone(self.db.users.find_one({'_id':'later'}))
        self.assertEqual(self.db.decisions.find_one({'_id':self.workspace['_id']}),self.workspace)

    def test_explicit_activation_rechecks_pins_and_removes_candidate_without_changing_source(self):
        original=self.db.users.find_one({'_id':self.user['_id']})
        pins=self.setup.prepare(STOPPED_CONFIRMATION);self.setup.deliver()
        env={'PDW_CONTROL_JOURNAL_ENABLED':'1','PDW_CONTROL_EPOCH':pins['epoch'],
             'PDW_CONTROL_ROOT_SHA256':pins['root_sha256']}
        with self.assertRaises(StorageError):assert_session_policy(self.db,self.user['_id'],env)
        with self.assertRaises(ControlChangeError):self.setup.activate(pins['epoch'],'f'*64,STOPPED_CONFIRMATION)
        result=self.setup.activate(pins['epoch'],pins['root_sha256'],STOPPED_CONFIRMATION)
        self.assertTrue(result['journal_ready']);self.assertFalse(result['live_access_enabled'])
        assert_session_policy(self.db,self.user['_id'],env)
        with self.assertRaises(StorageError):assert_session_policy(self.db,self.user['_id'],{'PDW_CONTROL_JOURNAL_ENABLED':'0'})
        self.assertNotIn('baseline_blob',self.fence.read_anchor())
        self.assertEqual(self.db.users.find_one({'_id':self.user['_id']}),original)
        self.assertEqual(self.db.decisions.find_one({'_id':self.workspace['_id']}),self.workspace)

    def test_source_drift_or_lease_loss_prevents_initial_activation(self):
        pins=self.setup.prepare(STOPPED_CONFIRMATION);self.setup.deliver()
        self.db.users.insert_one({'_id':'drift','state':'active'})
        with self.assertRaises(ControlChangeError):self.setup.activate(pins['epoch'],pins['root_sha256'],STOPPED_CONFIRMATION)
        self.assertEqual(self.fence.read_anchor()['phase'],'staged')
        self.db.users.delete_one({'_id':'drift'})
        renew=self.setup.lease.renew
        def replaced():
            self.db.maintenance_locks.update_one({'_id':'control_journal'},
                {'$set':{'owner':'replacement','lease_until':time.time()+180}})
            renew()
        self.setup.lease.renew=replaced
        with self.assertRaises(ControlChangeError):self.setup.activate(pins['epoch'],pins['root_sha256'],STOPPED_CONFIRMATION)
        self.assertEqual(self.fence.read_anchor()['phase'],'staged')


if __name__=='__main__':unittest.main()

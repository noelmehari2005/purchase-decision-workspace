"""Real staged compaction, random local fictional databases and fake B2 only."""
from copy import deepcopy
import os
import time
import unittest

from backend.tests.test_control_change_mongo import MongoControlFixture
from backend.app import control_journal as journal,backup_controls as controls
from backend.app.control_bootstrap import STOPPED_CONFIRMATION
from backend.app.control_change import ControlChangeError
from backend.app.control_fence import ANCHOR,MongoControlFence
from backend.app.control_hooks import assert_session_policy
from backend.app.control_rotation import ControlRotation
from backend.app.maintenance_lease import MaintenanceLease
from backend.app.workspaces import StorageError


@unittest.skipUnless(os.environ.get('PDW_TEST_CONTROL_MONGO')=='1',
                     'Set PDW_TEST_CONTROL_MONGO=1 for fictional journal rotation.')
class MongoControlRotationTests(MongoControlFixture):
    def setUp(self):
        super().setUp();self.histories={self.epoch:self.log};self.upload_count=0
        self.rotate=self.make_rotation()

    def make_rotation(self):
        lease=MaintenanceLease(self.db,name='control_journal')
        def upload(blob):
            self.upload_count+=1;record=journal.open_record(blob,self.key,self.source)
            self.histories.setdefault(record['epoch'],[]).append(blob);digest=journal.fingerprint(blob)
            return {'upload_acknowledged':True,'sha256':digest,'bytes':len(blob),
                    'file_name':'controls/'+record['epoch']+'/'+digest+'.pdwcontrol'}
        return ControlRotation(key=self.key,source_id=self.source,epoch=self.epoch,root_sha256=self.root,
            lease=lease,fence=MongoControlFence(self.db,lease),upload=upload,
            read_history=lambda epoch,root:{'provider_listing_completed':True,'records':list(self.histories.get(epoch,[]))})

    def test_compacts_completed_history_preserving_suppression_and_blocks_access_during_handover(self):
        def mutate(session):
            result=self.mutate(session)
            if result.applied:self.db.decisions.update_one({'_id':self.workspace['_id']},
                {'$set':{'deleted_at':self.marker['deleted_at']}},session=session)
            return result
        self.coordinator().run(self.intent,mutate,self.verify)
        original=deepcopy(self.log);source=self.db.decisions.find_one({'_id':self.workspace['_id']})
        pins=self.rotate.prepare(STOPPED_CONFIRMATION)
        oldenv={'PDW_CONTROL_JOURNAL_ENABLED':'1','PDW_CONTROL_EPOCH':self.epoch,'PDW_CONTROL_ROOT_SHA256':self.root}
        with self.assertRaises(StorageError):assert_session_policy(self.db,self.user['_id'],oldenv)
        self.assertTrue(self.rotate.deliver()['baseline_verified'])
        self.assertEqual(self.rotate.fence.read_anchor()['phase'],'rotation_staged')
        with self.assertRaises(ControlChangeError):self.rotate.switch(pins['epoch'],'f'*64,STOPPED_CONFIRMATION)
        self.rotate.switch(pins['epoch'],pins['root_sha256'],STOPPED_CONFIRMATION)
        with self.assertRaises(StorageError):assert_session_policy(self.db,self.user['_id'],oldenv)
        assert_session_policy(self.db,self.user['_id'],{**oldenv,'PDW_CONTROL_EPOCH':pins['epoch'],
            'PDW_CONTROL_ROOT_SHA256':pins['root_sha256']})
        state=journal.inspect_history(self.histories[pins['epoch']],self.key,self.source,pins['root_sha256'])
        self.assertEqual(state['deletion_ledger'],[self.marker]);self.assertEqual(state['next_sequence'],1)
        self.assertEqual(self.histories[self.epoch],original);self.assertEqual(len(original),3)
        self.assertEqual(self.db.decisions.find_one({'_id':self.workspace['_id']}),source)

    def test_accepted_upload_timeout_resolves_by_inspection_without_duplicate(self):
        pins=self.rotate.prepare(STOPPED_CONFIRMATION);send=self.rotate.upload
        def uncertain(blob):send(blob);raise RuntimeError('Fictional accepted response lost.')
        self.rotate.upload=uncertain
        with self.assertRaises(ControlChangeError):self.rotate.deliver()
        with self.assertRaises(ControlChangeError):self.rotate.deliver()
        self.assertEqual(self.upload_count,1)
        self.assertTrue(self.rotate.inspect()['baseline_verified'])
        self.rotate.switch(pins['epoch'],pins['root_sha256'],STOPPED_CONFIRMATION)
        self.assertEqual(self.upload_count,1)

    def test_source_drift_or_lease_replacement_does_not_switch_old_epoch(self):
        pins=self.rotate.prepare(STOPPED_CONFIRMATION);self.rotate.deliver()
        self.db.users.insert_one({'_id':'untracked','state':'active'})
        with self.assertRaises(ControlChangeError):self.rotate.switch(pins['epoch'],pins['root_sha256'],STOPPED_CONFIRMATION)
        self.assertEqual(self.rotate.fence.read_anchor()['epoch'],self.epoch)
        self.db.users.delete_one({'_id':'untracked'})
        renew=self.rotate.lease.renew
        def replaced():
            self.db.maintenance_locks.update_one({'_id':'control_journal'},
                {'$set':{'owner':'replacement','lease_until':time.time()+180}})
            renew()
        self.rotate.lease.renew=replaced
        with self.assertRaises(ControlChangeError):self.rotate.switch(pins['epoch'],pins['root_sha256'],STOPPED_CONFIRMATION)
        self.assertEqual(self.rotate.fence.read_anchor()['epoch'],self.epoch)
        self.assertEqual(self.rotate.fence.read_anchor()['phase'],'rotation_staged')

    def test_pending_and_purging_deadlines_survive_new_baseline_unchanged(self):
        stamp=time.time()
        pending={'_id':'pending','state':'pending_deletion','subject':'fictional|pending','deletion_id':'pending-id',
            'delete_requested_at':stamp-100,'delete_after':stamp-100+controls.RETENTION_SECONDS}
        purging={'_id':'purging','state':'purging','subject':'fictional|purging','deletion_id':'purging-id',
            'delete_requested_at':stamp-controls.RETENTION_SECONDS-100,'delete_after':stamp-100}
        marker={'_id':'account:purging','kind':'account','owner_id':'purging','delete_after':purging['delete_after'],
            'requested_at':purging['delete_requested_at'],'active_purged_at':stamp-10,
            'backup_removal_due':stamp-10+controls.RETENTION_SECONDS}
        self.db.users.insert_many([pending,purging]);self.db.deletion_ledger.insert_one(marker)
        checkpoint=controls.seal_controls([self.user,pending,purging],[marker],self.key,self.source,clock=stamp)
        self.log=[journal.baseline(checkpoint,self.key,self.source,clock=stamp)]
        self.root=journal.fingerprint(self.log[0]);self.epoch=journal.open_record(self.log[0],self.key,self.source)['epoch']
        self.histories={self.epoch:self.log}
        self.db.control_journal_state.replace_one({'_id':ANCHOR},{'_id':ANCHOR,'phase':'ready','epoch':self.epoch,
            'root_sha256':self.root,'head_sha256':self.root,'next_sequence':1})
        self.rotate=self.make_rotation();pins=self.rotate.prepare(STOPPED_CONFIRMATION);self.rotate.deliver()
        self.rotate.switch(pins['epoch'],pins['root_sha256'],STOPPED_CONFIRMATION)
        state=journal.inspect_history(self.histories[pins['epoch']],self.key,self.source,pins['root_sha256'])
        self.assertEqual({row['_id']:row for row in state['users']},{row['_id']:row for row in (self.user,pending,purging)})
        self.assertEqual(state['deletion_ledger'],[marker])
        self.assertEqual(self.db.users.find_one({'_id':'pending'}),pending)
        self.assertEqual(self.db.users.find_one({'_id':'purging'}),purging)
        self.assertEqual(self.db.deletion_ledger.find_one({'_id':marker['_id']}),marker)


if __name__=='__main__':unittest.main()

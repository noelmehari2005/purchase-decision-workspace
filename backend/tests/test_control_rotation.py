"""Rotation fault injection, fictional rows and encrypted transport only."""
from copy import deepcopy
import unittest
from unittest.mock import MagicMock,patch

from backend.app import control_rotation as rotation,control_journal as journal,backup_controls as controls
from backend.app.control_change import ControlChangeError
from backend.app.control_bootstrap import STOPPED_CONFIRMATION
from backend.tests.test_control_bootstrap import Rows


class RotationRows(Rows):
    def replace_one(self,query,new,**kwargs):
        matched=self.row is not None and all(self.row.get(k)==v for k,v in query.items())
        if matched:self.row=deepcopy(new)
        return type('Result',(),{'matched_count':int(matched)})()


class RotationTests(unittest.TestCase):
    def setUp(self):
        self.stamp=1_795_000_000;self.key=b'k'*32;self.source='fictional-rotation';self.session=object()
        self.users=[{'_id':'owner','state':'active'},
            {'_id':'pending','state':'pending_deletion','subject':'fixture|pending','deletion_id':'pending-id',
             'delete_requested_at':self.stamp-100,'delete_after':self.stamp-100+controls.RETENTION_SECONDS}]
        self.markers=[{'_id':'workspace:owner:gone','kind':'workspace','owner_id':'owner',
                       'decision_id':'gone','deleted_at':'2026-11-22T00:00:00Z'}]
        checkpoint=controls.seal_controls(self.users,self.markers,self.key,self.source,clock=self.stamp)
        blob=journal.baseline(checkpoint,self.key,self.source,clock=self.stamp)
        self.epoch=journal.open_record(blob,self.key,self.source,clock=self.stamp)['epoch'];self.root=journal.fingerprint(blob)
        self.histories={self.epoch:[blob]}
        self.lease=MagicMock();self.lease.acquire.return_value=True
        self.fence=MagicMock();self.fence.rows=RotationRows()
        self.fence.rows.row={'_id':rotation.ANCHOR,'phase':'ready','epoch':self.epoch,
            'root_sha256':self.root,'head_sha256':self.root,'next_sequence':1}
        self.fence.read_anchor.side_effect=lambda:{k:deepcopy(v) for k,v in self.fence.rows.row.items() if k!='_id'}
        self.fence._transaction.side_effect=lambda action:action(self.session)
        self.readpatch=patch.object(rotation,'read_control_rows',side_effect=lambda *args:(deepcopy(self.users),deepcopy(self.markers)))
        self.readpatch.start();self.addCleanup(self.readpatch.stop)
        self.upload=MagicMock(side_effect=self.send)
        self.load=MagicMock(side_effect=lambda epoch,root:{'provider_listing_completed':True,'records':list(self.histories.get(epoch,[]))})
        self.rotate=rotation.ControlRotation(key=self.key,source_id=self.source,epoch=self.epoch,root_sha256=self.root,
            lease=self.lease,fence=self.fence,upload=self.upload,read_history=self.load,clock=lambda:self.stamp)

    def send(self,blob):
        record=journal.open_record(blob,self.key,self.source,clock=self.stamp);digest=journal.fingerprint(blob)
        self.histories.setdefault(record['epoch'],[]).append(blob)
        return {'upload_acknowledged':True,'bytes':len(blob),'sha256':digest,
                'file_name':'controls/'+record['epoch']+'/'+digest+'.pdwcontrol'}

    def prepare(self):return self.rotate.prepare(STOPPED_CONFIRMATION)

    def test_verified_compaction_preserves_policy_and_requires_separate_exact_pin_switch(self):
        original=deepcopy((self.users,self.markers,self.histories[self.epoch]))
        pins=self.prepare();self.assertNotEqual(pins['epoch'],self.epoch)
        self.assertEqual(self.fence.rows.row['phase'],'rotation_pending');self.upload.assert_not_called()
        self.assertEqual(self.fence.rows.row['root_sha256'],self.root)
        self.assertTrue(self.rotate.deliver()['baseline_verified'])
        self.assertEqual(self.fence.rows.row['phase'],'rotation_staged')
        with self.assertRaises(ControlChangeError):self.rotate.switch(pins['epoch'],'f'*64,STOPPED_CONFIRMATION)
        result=self.rotate.switch(pins['epoch'],pins['root_sha256'],STOPPED_CONFIRMATION)
        self.assertTrue(result['journal_ready']);self.assertFalse(result['live_access_enabled'])
        self.assertEqual(self.fence.rows.row['epoch'],pins['epoch']);self.assertEqual(self.fence.rows.row['next_sequence'],1)
        state=journal.inspect_history(self.histories[pins['epoch']],self.key,self.source,pins['root_sha256'],clock=self.stamp)
        self.assertEqual(state['users'],self.users);self.assertEqual(state['deletion_ledger'],self.markers)
        self.assertEqual((self.users,self.markers,self.histories[self.epoch]),original)
        self.assertNotIn('rotation',self.fence.rows.row)

    def test_uncertain_upload_is_inspected_not_repeated(self):
        self.prepare()
        def uncertain(blob):self.send(blob);raise RuntimeError('PRIVATE token')
        self.upload.side_effect=uncertain
        with self.assertRaises(ControlChangeError) as error:self.rotate.deliver()
        self.assertNotIn('PRIVATE',str(error.exception))
        with self.assertRaises(ControlChangeError):self.rotate.deliver()
        self.assertEqual(self.upload.call_count,1)
        self.assertTrue(self.rotate.inspect()['baseline_verified'])

    def test_source_drift_before_capture_does_not_freeze_or_upload(self):
        self.users.append({'_id':'extra','state':'active'})
        with self.assertRaises(ControlChangeError):self.prepare()
        self.assertEqual(self.fence.rows.row['phase'],'ready');self.upload.assert_not_called()

    def test_source_drift_after_delivery_keeps_old_pins_and_blocks_switch(self):
        pins=self.prepare();self.rotate.deliver()
        self.users[1]['delete_after']+=1
        with self.assertRaises(ControlChangeError):self.rotate.switch(pins['epoch'],pins['root_sha256'],STOPPED_CONFIRMATION)
        self.assertEqual(self.fence.rows.row['phase'],'rotation_staged')
        self.assertEqual(self.fence.rows.row['epoch'],self.epoch)

    def test_late_old_prepare_cannot_stage(self):
        self.prepare()
        old=self.histories[self.epoch]
        intent={'operation_id':'a'*32,'operation':'workspace_delete','owner_id':'owner','decision_id':'late',
                'before':self.users[0],'after':self.users[0],'markers':[{'_id':'workspace:owner:late',
                    'kind':'workspace','owner_id':'owner','decision_id':'late'}]}
        old.append(journal.append(old,self.key,self.source,self.root,'prepare',intent,clock=self.stamp))
        with self.assertRaises(ControlChangeError):self.rotate.deliver()
        self.assertEqual(self.fence.rows.row['phase'],'rotation_pending')
        self.assertEqual(self.fence.rows.row['epoch'],self.epoch)

    def test_incomplete_listing_and_replaced_anchor_do_not_switch(self):
        self.prepare()
        self.load.side_effect=lambda *args:{'provider_listing_completed':False,'records':[]}
        with self.assertRaises(ControlChangeError):self.rotate.deliver()
        self.assertEqual(self.fence.rows.row['phase'],'rotation_pending')
        self.load.side_effect=lambda epoch,root:{'provider_listing_completed':True,'records':self.histories[epoch]}
        self.rotate.inspect();pins=self.rotate.inspect()
        original=self.fence._transaction.side_effect
        def replaced(action):
            self.fence.rows.row['head_sha256']='f'*64
            return original(action)
        self.fence._transaction.side_effect=replaced
        with self.assertRaises(ControlChangeError):self.rotate.switch(pins['epoch'],pins['root_sha256'],STOPPED_CONFIRMATION)
        self.assertEqual(self.fence.rows.row['epoch'],self.epoch)

    def test_busy_or_unconfirmed_rotation_has_no_source_or_provider_work(self):
        with self.assertRaises(ControlChangeError):self.rotate.prepare('yes')
        self.lease.acquire.assert_not_called()
        self.lease.acquire.return_value=False
        with self.assertRaises(ControlChangeError):self.prepare()
        self.load.assert_not_called();self.upload.assert_not_called()


if __name__=='__main__':unittest.main()

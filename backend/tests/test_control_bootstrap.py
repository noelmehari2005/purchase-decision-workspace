"""Initial setup faults using fictional policy and in-memory adapters."""
from copy import deepcopy
import unittest
from unittest.mock import MagicMock,patch

from backend.app import control_bootstrap as bootstrap,control_journal as journal
from backend.app.control_change import ControlChangeError


class Rows:
    def __init__(self):self.row=None
    def find_one(self,query,**kwargs):return deepcopy(self.row)
    def insert_one(self,row,**kwargs):self.row=deepcopy(row)
    def update_one(self,query,update,**kwargs):
        matched=self.row is not None and all(self.row.get(k)==v for k,v in query.items())
        if matched:self.row.update(deepcopy(update['$set']))
        return type('Result',(),{'matched_count':int(matched)})()
    def replace_one(self,query,new,**kwargs):
        matched=self.row is not None and all(self.row.get(k)==v for k,v in query.items())
        if matched:self.row=deepcopy(new)
        return type('Result',(),{'matched_count':int(matched)})()


class BootstrapTests(unittest.TestCase):
    def setUp(self):
        self.stamp=1_795_000_000;self.key=b'k'*32;self.source='fictional-bootstrap'
        self.lease=MagicMock();self.lease.acquire.return_value=True
        self.fence=MagicMock();self.fence.rows=Rows();self.session=object()
        self.fence._transaction.side_effect=lambda action:action(self.session)
        self.fence.read_anchor.side_effect=lambda:{k:v for k,v in self.fence.rows.row.items() if k!='_id'} if self.fence.rows.row else None
        self.rows=([{'_id':'owner','state':'active'}],[])
        self.readpatch=patch.object(bootstrap,'read_control_rows',side_effect=lambda *args:deepcopy(self.rows))
        self.read=self.readpatch.start();self.addCleanup(self.readpatch.stop)
        self.log=[];self.upload=MagicMock(side_effect=self.deliver)
        self.load=MagicMock(side_effect=lambda *args:{'provider_listing_completed':True,'records':list(self.log)})
        self.setup=bootstrap.ControlBootstrap(key=self.key,source_id=self.source,lease=self.lease,
            fence=self.fence,upload=self.upload,read_history=self.load,clock=lambda:self.stamp)

    def deliver(self,blob):
        self.log.append(blob);record=journal.open_record(blob,self.key,self.source,clock=self.stamp)
        digest=journal.fingerprint(blob)
        return {'upload_acknowledged':True,'sha256':digest,'bytes':len(blob),
                'file_name':'controls/'+record['epoch']+'/'+digest+'.pdwcontrol'}

    def prepare(self):return self.setup.prepare(bootstrap.STOPPED_CONFIRMATION)

    def test_prepare_then_verified_delivery_stops_at_staged(self):
        pins=self.prepare()
        self.assertFalse(pins['live_access_enabled']);self.assertFalse(pins['baseline_verified'])
        self.upload.assert_not_called()
        result=self.setup.deliver()
        self.assertTrue(result['baseline_verified']);self.assertFalse(result['offline_restore_authorized'])
        self.assertEqual(self.fence.rows.row['phase'],'staged');self.assertEqual(self.upload.call_count,1)
        self.read.assert_called_with(self.fence.database,self.session)
        self.assertEqual(self.setup.inspect(),result)
        with self.assertRaises(ControlChangeError):self.setup.deliver()
        self.assertEqual(self.upload.call_count,1)

    def test_confirmation_busy_or_existing_anchor_never_uploads_or_replaces(self):
        with self.assertRaises(ControlChangeError):self.setup.prepare('yes')
        self.lease.acquire.assert_not_called()
        self.lease.acquire.return_value=False
        with self.assertRaises(ControlChangeError):self.prepare()
        self.lease.acquire.return_value=True
        self.fence.rows.row={'_id':bootstrap.ANCHOR,'phase':'ready','epoch':'original'}
        with self.assertRaises(ControlChangeError):self.prepare()
        self.assertEqual(self.fence.rows.row['epoch'],'original');self.upload.assert_not_called()

    def test_accepted_upload_timeout_requires_inspection_not_retry(self):
        self.prepare()
        def uncertain(blob):self.deliver(blob);raise RuntimeError('PRIVATE token')
        self.upload.side_effect=uncertain
        with self.assertRaises(ControlChangeError) as error:self.setup.deliver()
        self.assertNotIn('PRIVATE',str(error.exception))
        self.assertEqual(self.fence.rows.row['phase'],'bootstrap_pending')
        with self.assertRaises(ControlChangeError):self.setup.deliver()
        self.assertEqual(self.upload.call_count,1)
        self.assertTrue(self.setup.inspect()['baseline_verified'])

    def test_partial_listing_source_drift_and_bad_ack_never_stage(self):
        for fault in ('listing','drift','ack'):
            self.setUp();self.prepare()
            if fault=='listing':self.load.side_effect=lambda *args:{'provider_listing_completed':False,'records':self.log}
            elif fault=='drift':self.rows[0].append({'_id':'new','state':'active'})
            else:self.upload.side_effect=lambda blob:{'upload_acknowledged':True}
            with self.subTest(fault=fault),self.assertRaises(ControlChangeError):self.setup.deliver()
            self.assertEqual(self.fence.rows.row['phase'],'bootstrap_pending')

    def test_tampered_pins_or_expired_epoch_do_not_upload(self):
        pins=self.prepare();self.fence.rows.row['root_sha256']='f'*64
        with self.assertRaises(ControlChangeError):self.setup.deliver()
        self.fence.rows.row['root_sha256']=pins['root_sha256']
        self.stamp+=journal.MAX_EPOCH_SECONDS
        with self.assertRaises(ControlChangeError):self.setup.deliver()
        self.upload.assert_not_called()

    def test_explicit_activation_requires_verified_baseline_and_discards_temporary_copy(self):
        pins=self.prepare()
        with self.assertRaises(ControlChangeError):self.setup.activate(pins['epoch'],pins['root_sha256'],bootstrap.STOPPED_CONFIRMATION)
        self.setup.deliver()
        with self.assertRaises(ControlChangeError):self.setup.activate(pins['epoch'],'f'*64,bootstrap.STOPPED_CONFIRMATION)
        with self.assertRaises(ControlChangeError):self.setup.activate(pins['epoch'],pins['root_sha256'],'yes')
        result=self.setup.activate(pins['epoch'],pins['root_sha256'],bootstrap.STOPPED_CONFIRMATION)
        self.assertTrue(result['journal_ready']);self.assertFalse(result['live_access_enabled'])
        self.assertFalse(result['offline_restore_authorized']);self.assertTrue(result['configuration_switch_required'])
        self.assertEqual(self.fence.rows.row['phase'],'ready');self.assertNotIn('baseline_blob',self.fence.rows.row)
        self.assertEqual(self.upload.call_count,1)

    def test_activation_rechecks_independent_listing_and_source_policy(self):
        pins=self.prepare();self.setup.deliver()
        self.load.side_effect=lambda *args:{'provider_listing_completed':False,'records':self.log}
        with self.assertRaises(ControlChangeError):self.setup.activate(pins['epoch'],pins['root_sha256'],bootstrap.STOPPED_CONFIRMATION)
        self.load.side_effect=lambda *args:{'provider_listing_completed':True,'records':self.log}
        self.rows[0].append({'_id':'new','state':'active'})
        with self.assertRaises(ControlChangeError):self.setup.activate(pins['epoch'],pins['root_sha256'],bootstrap.STOPPED_CONFIRMATION)
        self.assertEqual(self.fence.rows.row['phase'],'staged')


if __name__=='__main__':unittest.main()

"""Automatic handover fault injection; fake independent registry and storage."""
from copy import deepcopy
import unittest
from unittest.mock import MagicMock,patch

from backend.app import control_auto as auto,control_registry as registry,control_journal as journal,backup_controls as controls
from backend.app.backup_staging import SOURCE
from backend.app.control_bootstrap import ControlBootstrap,STOPPED_CONFIRMATION
from backend.app.control_change import ControlChangeError
from backend.tests.test_control_rotation import RotationRows


class FakeRegistry:
    def __init__(self,pointer=None):self.value=deepcopy(pointer);self.reads=0;self.publications=0;self.after_publish=None
    def read(self):self.reads+=1;return deepcopy(self.value)
    def publish(self,pointer):
        registry.validate_pointer(pointer)
        if self.value!=pointer:
            if self.value is None:
                if pointer['generation']!=0:raise ControlChangeError('No genesis.')
            elif pointer['previous_etag']!=registry.fingerprint(self.value) or pointer['generation']!=self.value['generation']+1:
                raise ControlChangeError('Conflicting publication.')
            self.value=deepcopy(pointer);self.publications+=1
        if self.after_publish:self.after_publish()
        return deepcopy(self.value)


class AutoTests(unittest.TestCase):
    def setUp(self):
        self.stamp=1_795_000_000;self.key=b'k'*32;self.session=object()
        self.users=[{'_id':'owner','state':'active'}];self.markers=[]
        checkpoint=controls.seal_controls(self.users,self.markers,self.key,SOURCE,clock=self.stamp)
        blob=journal.baseline(checkpoint,self.key,SOURCE,clock=self.stamp);root=journal.fingerprint(blob)
        epoch=journal.open_record(blob,self.key,SOURCE,clock=self.stamp)['epoch']
        self.registry=FakeRegistry(registry.initial_pointer(epoch,root));self.histories={epoch:[blob]}
        self.lease=MagicMock();self.lease.acquire.return_value=True
        self.fence=MagicMock();self.fence.rows=RotationRows()
        self.fence.rows.row={'_id':auto.ANCHOR,'phase':'ready','epoch':epoch,'root_sha256':root,'head_sha256':root,
            'next_sequence':1,'registry_pointer':deepcopy(self.registry.value),'epoch_started_at':self.stamp}
        self.fence.read_anchor.side_effect=lambda:{k:deepcopy(v) for k,v in self.fence.rows.row.items() if k!='_id'}
        self.fence._transaction.side_effect=lambda action:action(self.session)
        for module in ('backend.app.control_auto','backend.app.control_rotation','backend.app.control_bootstrap'):
            p=patch(module+'.read_control_rows',side_effect=lambda *args:(deepcopy(self.users),deepcopy(self.markers)))
            p.start();self.addCleanup(p.stop)
        self.upload=MagicMock(side_effect=self.send)
        self.load=MagicMock(side_effect=lambda epoch,root:{'provider_listing_completed':True,'records':list(self.histories.get(epoch,[]))})

    def send(self,blob):
        p=journal.open_record(blob,self.key,SOURCE,clock=self.stamp);digest=journal.fingerprint(blob)
        self.histories.setdefault(p['epoch'],[]).append(blob)
        return {'upload_acknowledged':True,'sha256':digest,'bytes':len(blob),
                'file_name':'controls/'+p['epoch']+'/'+digest+'.pdwcontrol'}

    def runner(self):
        anchor=self.fence.read_anchor()
        return auto.AutomaticRotation(key=self.key,source_id=SOURCE,epoch=anchor['epoch'],root_sha256=anchor['root_sha256'],
            lease=self.lease,fence=self.fence,registry=self.registry,read_history=self.load,upload=self.upload,clock=lambda:self.stamp)

    def test_not_due_check_does_not_download_history_or_upload(self):
        self.assertFalse(self.runner().run_automatic()['rotated'])
        self.load.assert_not_called();self.upload.assert_not_called();self.assertEqual(self.registry.reads,1)

    def test_due_rotation_publishes_before_switch_and_next_tick_uses_new_epoch(self):
        before=deepcopy(self.registry.value);self.stamp+=auto.ROTATE_SECONDS
        self.assertTrue(self.runner().run_automatic()['rotated'])
        anchor=self.fence.read_anchor();self.assertEqual(anchor['registry_pointer'],self.registry.value)
        self.assertEqual(self.registry.value['generation'],1);self.assertNotEqual(anchor['epoch'],before['epoch'])
        self.assertEqual(anchor['phase'],'ready');self.assertNotIn('auto_rotation',anchor)
        self.assertFalse(self.runner().run_automatic()['rotated']);self.assertEqual(self.upload.call_count,1)

    def test_accepted_upload_or_publication_timeout_resumes_existing_candidate(self):
        self.stamp+=auto.ROTATE_SECONDS
        def uncertain(blob):self.send(blob);raise RuntimeError('PRIVATE accepted upload timeout')
        self.upload.side_effect=uncertain
        with self.assertRaises(ControlChangeError):self.runner().run_automatic()
        self.assertEqual(self.fence.read_anchor()['phase'],'auto_rotating')
        self.upload.side_effect=self.send
        def lost():raise RuntimeError('PRIVATE accepted registry timeout')
        self.registry.after_publish=lost
        with self.assertRaises(ControlChangeError):self.runner().run_automatic()
        candidate=deepcopy(self.registry.value);self.registry.after_publish=None
        self.assertTrue(self.runner().run_automatic()['rotated'])
        self.assertEqual(self.upload.call_count,1);self.assertEqual(self.registry.value,candidate)
        self.assertEqual(self.registry.publications,1)

    def test_failed_uploads_retry_only_identical_ciphertext_with_a_durable_bound(self):
        self.stamp+=auto.ROTATE_SECONDS;self.upload.side_effect=RuntimeError('Fictional offline provider')
        for _ in range(auto.MAX_UPLOAD_ATTEMPTS+1):
            with self.assertRaises(ControlChangeError):self.runner().run_automatic()
        self.assertEqual(self.upload.call_count,auto.MAX_UPLOAD_ATTEMPTS)
        self.assertEqual(len({call.args[0] for call in self.upload.call_args_list}),1)
        self.assertEqual(self.registry.publications,0)

    def test_registry_drift_or_source_drift_never_activates_a_new_epoch(self):
        original=self.fence.read_anchor()['epoch'];self.stamp+=auto.ROTATE_SECONDS
        self.users.append({'_id':'untracked','state':'active'})
        with self.assertRaises(ControlChangeError):self.runner().run_automatic()
        self.upload.assert_not_called();self.assertEqual(self.fence.read_anchor()['phase'],'ready')
        self.users.pop()
        self.registry.value=registry.next_pointer(self.registry.value,'f'*32,'e'*64,'d'*64,1)
        with self.assertRaises(ControlChangeError):self.runner().run_automatic()
        self.assertEqual(self.fence.read_anchor()['epoch'],original)

    def test_initial_registered_activation_recovers_publication_response_loss(self):
        self.fence.rows.row=None;self.registry.value=None
        kwargs={'key':self.key,'source_id':SOURCE,'lease':self.lease,'fence':self.fence,
                'upload':self.upload,'read_history':self.load,'clock':lambda:self.stamp}
        setup=ControlBootstrap(**kwargs);pins=setup.prepare(STOPPED_CONFIRMATION);setup.deliver()
        bootstrap=auto.AutomaticBootstrap(registry=self.registry,**kwargs)
        def lost():raise RuntimeError('Fictional lost acknowledgement')
        self.registry.after_publish=lost
        with self.assertRaises(ControlChangeError):bootstrap.activate_registered(pins['epoch'],pins['root_sha256'],STOPPED_CONFIRMATION)
        self.assertEqual(self.fence.read_anchor()['phase'],'auto_initializing')
        self.registry.after_publish=None
        self.assertTrue(bootstrap.activate_registered(pins['epoch'],pins['root_sha256'],STOPPED_CONFIRMATION)['journal_ready'])
        self.assertEqual(self.registry.publications,1);self.assertEqual(self.fence.read_anchor()['registry_pointer'],self.registry.value)

    def test_rotation_copies_pending_and_purging_cutoffs_without_extending_them(self):
        pending={'_id':'pending','state':'pending_deletion','subject':'fictional|pending','deletion_id':'p',
                 'delete_requested_at':self.stamp-100,'delete_after':self.stamp-100+controls.RETENTION_SECONDS}
        purging={'_id':'purging','state':'purging','subject':'fictional|purging','deletion_id':'q',
                 'delete_requested_at':self.stamp-controls.RETENTION_SECONDS-100,'delete_after':self.stamp-100}
        self.users.extend([pending,purging])
        self.markers.append({'_id':'account:purging','kind':'account','owner_id':'purging','delete_after':purging['delete_after'],
            'requested_at':purging['delete_requested_at'],'active_purged_at':self.stamp-10,
            'backup_removal_due':self.stamp-10+controls.RETENTION_SECONDS})
        checkpoint=controls.seal_controls(self.users,self.markers,self.key,SOURCE,clock=self.stamp)
        blob=journal.baseline(checkpoint,self.key,SOURCE,clock=self.stamp);root=journal.fingerprint(blob)
        epoch=journal.open_record(blob,self.key,SOURCE,clock=self.stamp)['epoch']
        self.histories={epoch:[blob]};self.registry.value=registry.initial_pointer(epoch,root)
        self.fence.rows.row.update(epoch=epoch,root_sha256=root,head_sha256=root,registry_pointer=self.registry.value)
        before=deepcopy((self.users,self.markers));self.stamp+=auto.ROTATE_SECONDS
        self.runner().run_automatic();anchor=self.fence.read_anchor()
        state=journal.inspect_history(self.histories[anchor['epoch']],self.key,SOURCE,anchor['root_sha256'],clock=self.stamp)
        self.assertEqual((state['users'],state['deletion_ledger']),before)


if __name__=='__main__':unittest.main()

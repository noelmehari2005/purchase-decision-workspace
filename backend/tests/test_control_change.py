"""Failure injection at every write-ahead boundary; no external requests."""
from copy import deepcopy
import unittest
from unittest.mock import MagicMock,patch

from backend.app import control_journal as journal,backup_controls as controls
from backend.app.control_change import ControlChange,ControlChangeError,MutationResult
from backend.app.control_fence import MongoControlFence,ANCHOR


class ChangeTests(unittest.TestCase):
    def setUp(self):
        self.key=b'k'*32;self.source='fictional';self.stamp=1_795_000_000
        self.user={'_id':'owner','state':'active'}
        checkpoint=controls.seal_controls([self.user],[],self.key,self.source,clock=self.stamp)
        self.log=[journal.baseline(checkpoint,self.key,self.source,clock=self.stamp)]
        self.root=journal.fingerprint(self.log[0]);self.epoch=journal.open_record(self.log[0],self.key,self.source,clock=self.stamp)['epoch']
        self.lease=MagicMock();self.lease.acquire.return_value=True;self.fence=MagicMock()
        self.fence.read_anchor.return_value={'epoch':self.epoch,'root_sha256':self.root,'head_sha256':self.root,'next_sequence':1,'phase':'ready'}
        self.fence.reserve.return_value={'reservation':'fictional'}
        self.fence.apply.return_value=MutationResult(True,'result')
        self.build=MagicMock(return_value={'operation_id':'a'*32,'operation':'workspace_delete','owner_id':'owner',
            'decision_id':'work','before':self.user,'after':self.user,'markers':[{'_id':'workspace:owner:work',
            'kind':'workspace','owner_id':'owner','decision_id':'work','deleted_at':'2026-11-01T00:00:00Z'}]})
        self.mutate=MagicMock();self.verify=MagicMock()
        self.load=MagicMock(side_effect=lambda:{'provider_listing_completed':True,'records':list(self.log)})
        self.deliver=MagicMock(side_effect=self.upload)
        self.change=ControlChange(key=self.key,source_id=self.source,epoch=self.epoch,root_sha256=self.root,
            lease=self.lease,fence=self.fence,read_history=self.load,upload=self.deliver,clock=lambda:self.stamp)

    def upload(self,blob):
        self.log.append(blob)
        digest=journal.fingerprint(blob)
        return {'sha256':digest,'file_name':'controls/'+self.epoch+'/'+digest+'.pdwcontrol',
                'bytes':len(blob),'upload_acknowledged':True}

    def change_once(self):return self.change.run(self.build,self.mutate,self.verify)

    def test_prepare_precedes_fenced_apply_and_commit_precedes_success(self):
        events=[]
        self.deliver.side_effect=lambda blob:(events.append(journal.open_record(blob,self.key,self.source,clock=self.stamp)['kind']),self.upload(blob))[1]
        self.fence.apply.side_effect=lambda *args:(events.append('local-transaction'),MutationResult(True,'result'))[1]
        self.fence.complete.side_effect=lambda *args:events.append('anchor-complete')
        self.assertEqual(self.change_once(),'result')
        self.assertEqual(events,['prepare','local-transaction','commit','anchor-complete'])
        self.mutate.assert_not_called()  # The coordinator never bypasses the fence adapter.
        self.fence.apply.assert_called_once_with(self.fence.reserve.return_value,self.build.return_value,self.mutate,self.verify)
        self.lease.release.assert_called_once()

    def test_busy_or_unready_anchor_has_no_remote_or_local_mutation(self):
        self.lease.acquire.return_value=False
        with self.assertRaises(ControlChangeError):self.change_once()
        self.load.assert_not_called();self.deliver.assert_not_called();self.fence.apply.assert_not_called()
        self.lease.release.assert_not_called()
        self.lease.acquire.return_value=True;self.fence.read_anchor.return_value['phase']='prepared'
        with self.assertRaises(ControlChangeError):self.change_once()
        self.load.assert_not_called();self.deliver.assert_not_called();self.lease.release.assert_called_once()

    def test_wrong_root_stale_anchor_and_partial_listing_fail_before_prepare(self):
        baseline=deepcopy(self.fence.read_anchor.return_value)
        for changes in ({'head_sha256':'f'*64},{'next_sequence':2},{'root_sha256':'f'*64}):
            self.fence.read_anchor.return_value={**baseline,**changes}
            with self.subTest(changes=changes),self.assertRaises(ControlChangeError):self.change_once()
        self.fence.read_anchor.return_value=baseline;self.load.side_effect=None
        self.load.return_value={'records':self.log,'provider_listing_completed':False}
        with self.assertRaises(ControlChangeError):self.change_once()
        self.deliver.assert_not_called();self.fence.apply.assert_not_called()

    def test_uncertain_prepare_upload_never_applies_locally_or_sends_abort(self):
        def uncertain(blob):self.upload(blob);raise RuntimeError('PRIVATE provider response')
        self.deliver.side_effect=uncertain
        with self.assertRaises(ControlChangeError) as error:self.change_once()
        self.assertNotIn('PRIVATE',str(error.exception));self.assertEqual(self.deliver.call_count,1)
        self.fence.reserve.assert_not_called();self.fence.apply.assert_not_called()
        self.assertIsNotNone(journal.inspect_history(self.log,self.key,self.source,self.root,clock=self.stamp)['unresolved_intent'])

    def test_lease_loss_after_delivery_prevents_local_effect(self):
        self.lease.renew.side_effect=[None,RuntimeError('lost')]
        with self.assertRaises(ControlChangeError):self.change_once()
        self.assertEqual(self.deliver.call_count,1);self.fence.reserve.assert_not_called();self.fence.apply.assert_not_called()

    def test_reservation_or_local_database_uncertainty_never_invents_abort(self):
        for location in ('reserve','apply'):
            self.setUp();getattr(self.fence,location).side_effect=RuntimeError('PRIVATE database response')
            with self.subTest(location=location),self.assertRaises(ControlChangeError):self.change_once()
            self.assertEqual(self.deliver.call_count,1);self.fence.complete.assert_not_called()
            self.assertIsNotNone(journal.inspect_history(self.log,self.key,self.source,self.root,clock=self.stamp)['unresolved_intent'])

    def test_only_verified_definite_no_effect_can_be_aborted(self):
        self.fence.apply.return_value=MutationResult(False,'unchanged')
        self.assertEqual(self.change_once(),'unchanged')
        self.assertEqual(journal.open_record(self.log[-1],self.key,self.source,clock=self.stamp)['kind'],'abort')
        self.assertEqual(journal.inspect_history(self.log,self.key,self.source,self.root,clock=self.stamp)['users'],[self.user])

    def test_uncertain_commit_and_failed_final_anchor_do_not_report_success_or_retry(self):
        for fault in ('upload','anchor'):
            self.setUp()
            if fault=='upload':
                def deliver(blob):
                    receipt=self.upload(blob)
                    if len(self.log)==3:raise RuntimeError('PRIVATE accepted-but-timed-out')
                    return receipt
                self.deliver.side_effect=deliver
            else:self.fence.complete.side_effect=RuntimeError('PRIVATE commit result')
            with self.subTest(fault=fault),self.assertRaises(ControlChangeError):self.change_once()
            self.assertEqual(self.deliver.call_count,2);self.lease.release.assert_called_once()

    def test_bad_upload_acknowledgement_or_invalid_outcome_cannot_finish(self):
        self.deliver.side_effect=lambda blob:{'upload_acknowledged':True,'sha256':'wrong'}
        with self.assertRaises(ControlChangeError):self.change_once()
        self.fence.apply.assert_not_called()
        self.setUp();self.fence.apply.return_value=True
        with self.assertRaises(ControlChangeError):self.change_once()
        self.assertEqual(self.deliver.call_count,1);self.fence.complete.assert_not_called()

    def test_record_capacity_reserves_completion_before_preparing_or_mutating(self):
        with patch.object(journal,'MAX_RECORDS',2):
            with self.assertRaises(ControlChangeError):self.change_once()
        self.build.assert_not_called();self.deliver.assert_not_called()
        self.fence.reserve.assert_not_called();self.fence.apply.assert_not_called()
        self.assertEqual(len(self.log),1)

    def test_byte_capacity_reserves_full_outcome_before_delivery_or_mutation(self):
        limit=len(self.log[0])+journal.MAX_BYTES+len(journal.MAGIC)+28
        with patch.object(journal,'MAX_HISTORY_BYTES',limit):
            with self.assertRaises(ControlChangeError):self.change_once()
        self.deliver.assert_not_called();self.fence.reserve.assert_not_called();self.fence.apply.assert_not_called()
        self.assertEqual(len(self.log),1)

    def interrupted(self,phase='applied',ending=None):
        prepared=journal.append(self.log,self.key,self.source,self.root,'prepare',self.build.return_value,clock=self.stamp)
        self.log.append(prepared)
        self.fence.read_anchor.return_value.update(phase=phase,head_sha256=journal.fingerprint(prepared),
            next_sequence=2,operation_id=self.build.return_value['operation_id'],owner_id='owner')
        if ending:self.log.append(journal.append(self.log,self.key,self.source,self.root,ending,
            {'operation_id':self.build.return_value['operation_id'],'prepare_sha256':journal.fingerprint(prepared)},clock=self.stamp))

    def test_reconcile_applied_or_definitely_absent_never_replays_mutation(self):
        for phase,kind in (('applied','commit'),('prepared','abort'),('effect_absent','abort')):
            self.setUp();self.interrupted(phase)
            with self.subTest(phase=phase):
                result=self.change.reconcile(self.verify)
                self.assertEqual(result,{'reconciled':True,'outcome':kind,'offline_restore_authorized':False})
                self.assertEqual(journal.open_record(self.log[-1],self.key,self.source,clock=self.stamp)['kind'],kind)
                self.fence.confirm_reconciliation.assert_called_once()
                self.fence.apply.assert_not_called();self.mutate.assert_not_called()

    def test_reconcile_accepted_ending_does_not_upload_a_second_outcome(self):
        for phase,kind in (('applied','commit'),('effect_absent','abort')):
            self.setUp();self.interrupted(phase,kind)
            self.change.reconcile(self.verify)
            self.deliver.assert_not_called();self.fence.complete.assert_called_once()

    def test_reconcile_orphan_prepare_reserves_before_source_verification(self):
        original=deepcopy(self.fence.read_anchor.return_value)
        self.interrupted('prepared');self.fence.read_anchor.return_value=original
        self.fence.reserve.return_value={**original,'phase':'prepared','head_sha256':journal.fingerprint(self.log[-1]),
            'next_sequence':2,'operation_id':self.build.return_value['operation_id'],'owner_id':'owner'}
        self.assertEqual(self.change.reconcile(self.verify)['outcome'],'abort')
        self.fence.reserve.assert_called_once();self.fence.apply.assert_not_called()

    def test_reconcile_contradiction_bad_pins_sequence_and_owner_remain_blocked(self):
        for changes in ({'root_sha256':'f'*64},{'head_sha256':'f'*64},{'next_sequence':0},
                        {'next_sequence':True},{'owner_id':'other'},{'phase':'applying'}):
            self.setUp();self.interrupted();self.fence.read_anchor.return_value.update(changes)
            with self.subTest(changes=changes),self.assertRaises(ControlChangeError):self.change.reconcile(self.verify)
            self.deliver.assert_not_called();self.fence.complete.assert_not_called()
        self.setUp();self.interrupted('applied','abort')
        with self.assertRaises(ControlChangeError):self.change.reconcile(self.verify)
        self.fence.confirm_reconciliation.assert_not_called()

    def test_reconcile_failed_source_proof_or_uncertain_upload_never_completes(self):
        self.interrupted('prepared')
        self.fence.confirm_reconciliation.side_effect=ControlChangeError('Source not proven.')
        with self.assertRaises(ControlChangeError):self.change.reconcile(self.verify)
        self.deliver.assert_not_called();self.fence.complete.assert_not_called()
        self.setUp();self.interrupted()
        def uncertain(blob):self.upload(blob);raise RuntimeError('PRIVATE credential')
        self.deliver.side_effect=uncertain
        with self.assertRaises(ControlChangeError) as error:self.change.reconcile(self.verify)
        self.assertNotIn('PRIVATE',str(error.exception));self.fence.complete.assert_not_called()
        self.assertEqual(self.deliver.call_count,1)

    def test_reconcile_current_ready_anchor_is_noop_not_recovery_authority(self):
        self.assertEqual(self.change.reconcile(self.verify),{'reconciled':False,'offline_restore_authorized':False})
        self.deliver.assert_not_called();self.fence.confirm_reconciliation.assert_not_called()


class MongoFenceTests(unittest.TestCase):
    def setUp(self):
        self.db=MagicMock();self.lease=MagicMock();self.lease.name='control_journal';self.lease.owner='fictional-owner'
        self.fence=MongoControlFence(self.db,self.lease,clock=lambda:100)
        self.db.maintenance_locks.update_one.return_value.matched_count=1
        self.db.control_journal_state.update_one.return_value.matched_count=1
        self.session=self.db.client.start_session.return_value.__enter__.return_value
        self.reservation={'epoch':'a'*32,'root_sha256':'b'*64,'head_sha256':'c'*64,'next_sequence':2,'operation_id':'d'*32}

    def test_mandatory_snapshot_majority_transaction_shares_session_with_guard_mutation_and_verifier(self):
        mutate=MagicMock(return_value=MutationResult(True,'done'));verify=MagicMock(return_value=True)
        self.assertEqual(self.fence.apply(self.reservation,{'intent':'fictional'},mutate,verify).value,'done')
        options=self.session.start_transaction.call_args.kwargs
        self.assertEqual(options['read_concern'].document,{'level':'snapshot'})
        self.assertEqual(options['write_concern'].document,{'w':'majority'})
        mutate.assert_called_once_with(self.session);verify.assert_called_once_with(self.session,{'intent':'fictional'},True)
        self.assertEqual(self.db.maintenance_locks.update_one.call_args.kwargs['session'],self.session)
        for call in self.db.control_journal_state.update_one.call_args_list:
            self.assertEqual(call.kwargs['session'],self.session)
        self.assertEqual(self.db.maintenance_locks.update_one.call_args.args[0],
                         {'_id':'control_journal','owner':'fictional-owner','lease_until':{'$gt':100}})

    def test_expired_owner_and_wrong_anchor_never_call_mutation(self):
        mutate=MagicMock();verify=MagicMock()
        self.db.maintenance_locks.update_one.return_value.matched_count=0
        with self.assertRaises(ControlChangeError):self.fence.apply(self.reservation,{},mutate,verify)
        mutate.assert_not_called()
        self.db.maintenance_locks.update_one.return_value.matched_count=1
        self.db.control_journal_state.update_one.return_value.matched_count=0
        with self.assertRaises(ControlChangeError):self.fence.apply(self.reservation,{},mutate,verify)
        mutate.assert_not_called()

    def test_unsupported_transaction_and_failed_verification_have_no_fallback(self):
        mutate=MagicMock(return_value=MutationResult(True));verify=MagicMock(return_value=False)
        with self.assertRaises(ControlChangeError):self.fence.apply(self.reservation,{},mutate,verify)
        self.db.client.start_session.side_effect=RuntimeError('PRIVATE connection')
        mutate.reset_mock()
        with self.assertRaises(ControlChangeError) as error:self.fence.apply(self.reservation,{},mutate,verify)
        self.assertNotIn('PRIVATE',str(error.exception));mutate.assert_not_called()

    def test_definite_no_effect_is_verified_and_completion_requires_exact_phase(self):
        mutate=MagicMock(return_value=MutationResult(False,'no change'));verify=MagicMock(return_value=True)
        self.fence.apply(self.reservation,{},mutate,verify)
        verify.assert_called_once_with(self.session,{},False)
        self.fence.complete(self.reservation,'e'*64,'abort')
        query=self.db.control_journal_state.update_one.call_args.args[0]
        self.assertEqual(query,{'_id':ANCHOR,**self.reservation,'phase':'effect_absent'})
        with self.assertRaises(ControlChangeError):self.fence.complete(self.reservation,'e'*64,'invalid')

    def test_reconciliation_proof_uses_same_fenced_transaction_and_never_mutates_business_data(self):
        verify=MagicMock(return_value=True)
        self.fence.confirm_reconciliation(self.reservation,{'operation':'fictional'},'prepared',verify)
        verify.assert_called_once_with(self.session,{'operation':'fictional'},False)
        self.assertEqual(self.db.control_journal_state.update_one.call_args.args[1],{'$set':{'phase':'effect_absent'}})
        verify.return_value=False
        with self.assertRaises(ControlChangeError):self.fence.confirm_reconciliation(self.reservation,{},'applied',verify)


if __name__=='__main__':unittest.main()

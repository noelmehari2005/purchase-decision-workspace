"""Fictional journal safety model: integrity is never latest-state authority."""
from copy import deepcopy
import unittest
from unittest.mock import patch

from backend.app import control_journal as journal
from backend.app import backup_controls as controls
from backend.app.backup_archive import BackupError,restore_plan


class JournalTests(unittest.TestCase):
    def setUp(self):
        self.key=b'k'*32;self.source='fictional-source';self.stamp=1_795_000_000
        self.active={'_id':'owner','state':'active'}
        checkpoint=controls.seal_controls([self.active],[],self.key,self.source,clock=self.stamp)
        self.log=[journal.baseline(checkpoint,self.key,self.source,clock=self.stamp)]
        self.root=journal.fingerprint(self.log[0]);self.tick=self.stamp+1;self.counter=0

    def state(self,log=None):return journal.inspect_history(self.log if log is None else log,self.key,self.source,self.root,clock=self.tick)
    def add(self,kind,data):
        self.log.append(journal.append(self.log,self.key,self.source,self.root,kind,data,clock=self.tick))
        self.tick+=1
        return self.log[-1]

    def intent(self,op,before,after,markers=None,decision=None):
        self.counter+=1
        return {'operation_id':f'{self.counter:032x}','operation':op,'owner_id':'owner',
                'decision_id':decision,'before':deepcopy(before),'after':deepcopy(after),'markers':markers or []}

    def request(self):
        return self.intent('request_deletion',self.state()['users'][0],
                           {'_id':'owner','state':'pending_deletion','delete_requested_at':self.tick,
                            'delete_after':self.tick+controls.RETENTION_SECONDS,'deletion_id':'fictional-deletion',
                            'subject':'auth0|fictional'})

    def finish(self,kind='commit'):
        pending=self.state()['unresolved_intent']
        self.add(kind,{'operation_id':pending['operation_id'],'prepare_sha256':journal.fingerprint(self.log[-1])})

    def test_baseline_is_encrypted_purpose_separated_and_never_restore_authority(self):
        state=self.state();self.assertTrue(state['history_integrity_verified'])
        self.assertFalse(state['history_completeness_verified']);self.assertFalse(state['offline_restore_authorized'])
        self.assertNotIn('captured_at',state);self.assertNotIn(b'owner',self.log[0])
        with self.assertRaises(BackupError):controls.open_controls(self.log[0],self.key,self.source,clock=self.tick)
        with self.assertRaises(BackupError):
            restore_plan({'source_id':self.source,'expires_at':self.tick+100,'collections':{
                'users':[self.active],'decisions':[],'snapshots':[],'deletion_ledger':[]}},state,clock=self.tick)

    def test_request_prepare_does_not_masquerade_as_complete_and_commit_updates_policy(self):
        request=self.request();self.add('prepare',request)
        interrupted=self.state();self.assertEqual(interrupted['unresolved_intent'],request)
        self.assertFalse(interrupted['offline_restore_authorized'])
        self.finish();self.assertIsNone(self.state()['unresolved_intent'])
        self.assertEqual(self.state()['users'],[request['after']])

    def test_incomplete_cancellation_does_not_reactivate_and_expired_cancel_fails(self):
        self.add('prepare',self.request());self.finish()
        before=self.state()['users'][0]
        cancel=self.intent('cancel_deletion',before,{'_id':'owner','state':'active','restored_at':self.tick})
        self.add('prepare',cancel)
        self.assertEqual(self.state()['users'][0]['state'],'pending_deletion')
        self.finish();self.assertEqual(self.state()['users'][0]['state'],'active')
        # A new request is independently timed; old cancellation cannot erase it.
        self.add('prepare',self.request());self.finish();before=self.state()['users'][0]
        self.tick=before['delete_after']
        with self.assertRaises(BackupError):self.add('prepare',self.intent('cancel_deletion',before,
            {'_id':'owner','state':'active','restored_at':self.tick}))

    def test_unresolved_intent_blocks_next_change_and_outcome_must_match_exact_intent(self):
        self.add('prepare',self.request());pending=self.state()['unresolved_intent']
        with self.assertRaises(BackupError):self.add('prepare',self.request())
        for data in ({'operation_id':'f'*32,'prepare_sha256':journal.fingerprint(self.log[-1])},
                     {'operation_id':pending['operation_id'],'prepare_sha256':'0'*64}):
            with self.assertRaises(BackupError):self.add('commit',data)
        self.finish('abort');self.assertEqual(self.state()['users'],[self.active])

    def test_reused_operation_and_duplicate_commit_are_rejected(self):
        intent=self.request();self.add('prepare',intent);self.finish('abort')
        with self.assertRaises(BackupError):self.add('prepare',intent)
        with self.assertRaises(BackupError):self.add('commit',{'operation_id':intent['operation_id'],'prepare_sha256':'0'*64})

    def test_workspace_delete_cannot_modify_an_account_or_other_owner(self):
        marker={'_id':'workspace:owner:work','kind':'workspace','owner_id':'owner','decision_id':'work',
                'deleted_at':'2026-11-01T00:00:00Z'}
        intent=self.intent('workspace_delete',self.active,self.active,[marker],decision='work')
        self.add('prepare',intent);self.finish();self.assertEqual(self.state()['deletion_ledger'],[marker])
        changed=deepcopy(marker);changed['deleted_at']='2026-11-02T00:00:00Z'
        with self.assertRaises(BackupError):self.add('prepare',self.intent('workspace_delete',self.active,self.active,[changed],decision='work'))
        foreign={**marker,'_id':'workspace:other:work','owner_id':'other'}
        with self.assertRaises(BackupError):self.add('prepare',self.intent('workspace_delete',self.active,self.active,[foreign],decision='work'))

    def test_purge_preserves_immutable_cutoffs_and_can_never_be_cancelled(self):
        self.add('prepare',self.request());self.finish();pending=self.state()['users'][0]
        self.tick=pending['delete_after'];marker={'_id':'account:owner','kind':'account','owner_id':'owner',
            'delete_after':pending['delete_after'],'requested_at':pending['delete_requested_at']}
        self.add('prepare',self.intent('begin_purge',pending,{**pending,'state':'purging'},[marker]));self.finish()
        purging=self.state()['users'][0]
        with self.assertRaises(BackupError):self.add('prepare',self.intent('cancel_deletion',purging,
            {'_id':'owner','state':'active','restored_at':self.tick}))
        purged={**marker,'active_purged_at':self.tick,'backup_removal_due':self.tick+controls.RETENTION_SECONDS}
        self.add('prepare',self.intent('finish_purge',purging,{'_id':'owner','state':'deleted'},[purged]));self.finish()
        self.assertEqual(self.state()['deletion_ledger'],[purged])
        with self.assertRaises(BackupError):self.add('prepare',self.intent('create_user',None,self.active))

    def test_purge_cannot_begin_early_or_extend_old_deadlines(self):
        self.add('prepare',self.request());self.finish();before=self.state()['users'][0]
        marker={'_id':'account:owner','kind':'account','owner_id':'owner',
                'delete_after':before['delete_after'],'requested_at':before['delete_requested_at']}
        with self.assertRaises(BackupError):self.add('prepare',self.intent('begin_purge',before,{**before,'state':'purging'},[marker]))
        self.tick=before['delete_after']
        with self.assertRaises(BackupError):self.add('prepare',self.intent('begin_purge',before,{**before,'state':'purging'},[{**marker,'delete_after':self.tick+10}]))

    def test_missing_reordered_forked_cross_epoch_or_corrupted_records_fail_closed(self):
        self.add('prepare',self.request());self.finish()
        variants=[self.log[1:],self.log[:1]+self.log[2:],self.log[:1]+self.log[1:][::-1],
                  self.log+[self.log[-1]],self.log[:1]+[self.log[1][:-1]+b'x']]
        fork=journal.open_record(self.log[-1],self.key,self.source,clock=self.tick)
        fork['epoch']='f'*32
        variants.append(self.log[:-1]+[journal.seal_record(fork,self.key)])
        for log in variants:
            with self.subTest(length=len(log)),self.assertRaises(BackupError):self.state(log)

    def test_old_valid_prefix_is_explicitly_incomplete_not_an_offline_success(self):
        self.add('prepare',self.request());self.finish()
        for length in (1,2,3):
            state=self.state(self.log[:length])
            self.assertTrue(state['history_integrity_verified'])
            self.assertFalse(state['history_completeness_verified']);self.assertFalse(state['offline_restore_authorized'])

    def test_wrong_key_source_root_and_stale_baseline_are_rejected(self):
        for key,source,root in ((b'x'*32,self.source,self.root),(self.key,'other',self.root),(self.key,self.source,'f'*64)):
            with self.assertRaises(BackupError):journal.inspect_history(self.log,key,source,root,clock=self.tick)
        self.tick=self.stamp+journal.MAX_EPOCH_SECONDS
        with self.assertRaises(BackupError):self.state()

    def test_sequence_time_and_budget_bounds(self):
        with patch.object(journal,'MAX_RECORDS',1),self.assertRaises(BackupError):self.add('prepare',self.request())
        with patch.object(journal,'MAX_HISTORY_BYTES',1),self.assertRaises(BackupError):self.state()
        self.tick=self.stamp-1
        with self.assertRaises(BackupError):self.add('prepare',self.request())


if __name__=='__main__':unittest.main()

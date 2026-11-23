"""Pure recovery inputs: encrypted archive/log only, no primary connection."""
from copy import deepcopy
import unittest

from backend.app import backup_archive as archive,backup_controls as controls,control_journal as journal
from backend.app.control_quarantine import quarantine_plan
from backend.tests.test_backup_archive import sample,STAMP


class QuarantineTests(unittest.TestCase):
    def setUp(self):
        self.archive_key=b'a'*32;self.key=b'c'*32;self.source='fictional-offline';self.clock=STAMP+1000
        self.rows=sample();self.blob=archive.seal(self.rows,self.archive_key,self.source,clock=STAMP)
        self.users=[{'_id':row['_id'],'state':'active'} for row in self.rows['users']]
        checkpoint=controls.seal_controls(self.users,[],self.key,self.source,clock=STAMP)
        self.log=[journal.baseline(checkpoint,self.key,self.source,clock=STAMP)]
        self.root=journal.fingerprint(self.log[0])

    def plan(self,records=None,head=None):
        records=self.log if records is None else records
        return quarantine_plan(self.blob,self.archive_key,records,self.key,self.source,self.root,
                               journal.fingerprint(self.log[-1]) if head is None else head,clock=self.clock)

    def append(self,kind,data,stamp=None):
        self.log.append(journal.append(self.log,self.key,self.source,self.root,kind,data,
                                       clock=self.clock if stamp is None else stamp))

    def prepare(self,op='workspace_delete',before=None,after=None,markers=None,decision='gone'):
        intent={'operation_id':'1'*32,'operation':op,'owner_id':'a','decision_id':decision,
                'before':self.users[0] if before is None else before,
                'after':self.users[0] if after is None else after,'markers':[] if markers is None else markers}
        self.append('prepare',intent);return intent

    def test_old_baseline_is_not_relabelled_fresh_or_authorized(self):
        result=self.plan()
        self.assertEqual(result['baseline_captured_at'],STAMP)
        for key in ('history_completeness_verified','offline_restore_authorized','primary_database_used','live_access_enabled'):
            self.assertFalse(result[key])
        self.assertNotIn('captured_at',result)

    def test_committed_and_uncertain_workspace_deletion_both_suppress_old_content(self):
        marker={'_id':'workspace:a:gone','owner_id':'a','kind':'workspace','decision_id':'gone',
                'deleted_at':'2026-11-01T00:00:00Z'}
        intent=self.prepare(markers=[marker]);before=deepcopy((self.blob,self.log))
        result=self.plan();plan=result['plan']
        self.assertTrue(result['unresolved_intent_restricted'])
        self.assertNotIn('state',next(row for row in plan['decisions'] if row['id']=='gone'))
        self.assertFalse(any(row['decision_id']=='gone' for row in plan['snapshots']))
        self.assertEqual((self.blob,self.log),before)
        digest=journal.fingerprint(self.log[-1])
        self.append('commit',{'operation_id':intent['operation_id'],'prepare_sha256':digest})
        self.assertFalse(self.plan()['unresolved_intent_restricted'])
        self.assertNotIn('state',next(row for row in self.plan()['plan']['decisions'] if row['id']=='gone'))

    def test_uncertain_request_preserves_deadline_and_exact_expiry_suppresses_data(self):
        pending={**self.users[0],'state':'pending_deletion','subject':'fictional|a','deletion_id':'delete',
                 'delete_requested_at':self.clock,'delete_after':self.clock+controls.RETENTION_SECONDS}
        self.prepare('request_deletion',after=pending,decision=None)
        user=next(row for row in self.plan()['plan']['users'] if row['_id']=='a')
        self.assertEqual(user['delete_after'],pending['delete_after']);self.assertEqual(user['state'],'pending_deletion')
        # A later independent baseline can retain an old recovery deadline even
        # while the selected archive remains within its separate validity.
        self.clock+=1
        expired={**pending,'delete_requested_at':self.clock-controls.RETENTION_SECONDS,'delete_after':self.clock}
        checkpoint=controls.seal_controls([expired,self.users[1]],[],self.key,self.source,clock=self.clock)
        self.log=[journal.baseline(checkpoint,self.key,self.source,clock=self.clock)]
        self.root=journal.fingerprint(self.log[0])
        self.assertFalse(any(row['owner_id']=='a' for row in self.plan()['plan']['decisions']))

    def test_uncertain_cancellation_keeps_prior_pending_state(self):
        pending={**self.users[0],'state':'pending_deletion','subject':'fictional|a','deletion_id':'delete',
                 'delete_requested_at':STAMP,'delete_after':STAMP+controls.RETENTION_SECONDS}
        checkpoint=controls.seal_controls([pending,self.users[1]],[],self.key,self.source,clock=STAMP)
        self.log=[journal.baseline(checkpoint,self.key,self.source,clock=STAMP)];self.root=journal.fingerprint(self.log[0])
        self.prepare('cancel_deletion',before=pending,after={'_id':'a','state':'active','restored_at':self.clock},decision=None)
        restored=next(row for row in self.plan()['plan']['users'] if row['_id']=='a')
        self.assertEqual(restored['state'],'pending_deletion');self.assertEqual(restored['delete_after'],pending['delete_after'])

    def test_missing_suffix_wrong_source_key_expiry_or_head_fail_closed(self):
        self.prepare(markers=[{'_id':'workspace:a:gone','owner_id':'a','kind':'workspace','decision_id':'gone'}])
        with self.assertRaises(archive.BackupError):self.plan(records=self.log[:1])
        with self.assertRaises(archive.BackupError):self.plan(head='f'*64)
        self.key=b'x'*32
        with self.assertRaises(archive.BackupError):self.plan()
        self.key=b'c'*32;self.clock=STAMP+archive.RETENTION_SECONDS
        with self.assertRaises(archive.BackupError):self.plan()

    def test_uncertain_purge_and_finish_keep_retry_identity_and_original_cutoffs(self):
        pending={'_id':'a','state':'pending_deletion','subject':'fictional|a','deletion_id':'delete',
                 'delete_requested_at':STAMP+500-controls.RETENTION_SECONDS,'delete_after':STAMP+500}
        checkpoint=controls.seal_controls([pending,self.users[1]],[],self.key,self.source,clock=STAMP)
        self.log=[journal.baseline(checkpoint,self.key,self.source,clock=STAMP)];self.root=journal.fingerprint(self.log[0])
        purging={**pending,'state':'purging'}
        marker={'_id':'account:a','kind':'account','owner_id':'a','delete_after':pending['delete_after'],
                'requested_at':pending['delete_requested_at'],'active_purged_at':self.clock,
                'backup_removal_due':self.clock+controls.RETENTION_SECONDS}
        self.prepare('begin_purge',before=pending,after=purging,markers=[marker],decision=None)
        result=self.plan()['plan']
        self.assertFalse(any(row['owner_id']=='a' for row in result['decisions']))
        self.assertEqual(next(row for row in result['users'] if row['_id']=='a')['subject'],'fictional|a')
        self.append('commit',{'operation_id':'1'*32,'prepare_sha256':journal.fingerprint(self.log[-1])})
        self.append('prepare',{'operation_id':'2'*32,'operation':'finish_purge','owner_id':'a','decision_id':None,
            'before':purging,'after':{'_id':'a','state':'deleted'},'markers':[{**marker,'completed_at':self.clock}]})
        result=self.plan()['plan'];user=next(row for row in result['users'] if row['_id']=='a')
        self.assertEqual(user['state'],'purging');self.assertEqual(user['delete_after'],pending['delete_after'])
        latest=next(row for row in result['deletion_ledger'] if row['_id']=='account:a')
        self.assertEqual(latest,marker);self.assertNotIn('completed_at',latest)


if __name__=='__main__':unittest.main()

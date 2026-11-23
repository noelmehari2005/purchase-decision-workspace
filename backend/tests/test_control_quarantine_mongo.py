"""Destroy the owned fictional source, restore only from encrypted inputs."""
from copy import deepcopy
import os
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from backend.tests.test_control_change_mongo import MongoControlFixture
from backend.app import backup_archive as archive,backup_controls as controls,control_journal as journal
from backend.app.backup_recovery import verify_local_restore
from backend.app.control_quarantine import quarantine_plan


@unittest.skipUnless(os.environ.get('PDW_TEST_CONTROL_MONGO')=='1',
                     'Set PDW_TEST_CONTROL_MONGO=1 for fictional primary-unavailable recovery.')
class MongoControlQuarantineTests(MongoControlFixture):
    def cleanup_fixture(self):
        if getattr(self,'source_removed',False):self.client.close()
        else:super().cleanup_fixture()

    def test_primary_source_removed_before_restore_newer_deletions_and_no_old_sessions(self):
        stamp=time.time();owner=self.user['_id'];other='fictional-other'
        self.db.users.insert_one({'_id':other,'state':'active','subject':'fictional|other'})
        self.db.decisions.update_one({'_id':self.workspace['_id']},{'$set':{'state':archive.sample_workspace()}})
        self.db.decisions.insert_many([
            {'_id':owner+':keep','owner_id':owner,'id':'keep','revision':2,'state':archive.sample_workspace()},
            {'_id':other+':private','owner_id':other,'id':'private','revision':1,'state':archive.sample_workspace()}])
        self.db.snapshots.insert_one({'_id':owner+':fictional-work:review','owner_id':owner,
            'decision_id':'fictional-work','id':'review','state':archive.sample_workspace()})
        self.db.app_sessions.insert_one({'_id':'old-session','owner_id':owner})
        rows={name:list(self.db[name].find({})) for name in archive.COLLECTIONS}
        archive_key=b'a'*32;blob=archive.seal(rows,archive_key,self.source,clock=stamp)
        pending={'_id':other,'state':'pending_deletion','subject':'fictional|other','deletion_id':'delete',
                 'delete_requested_at':stamp+500-controls.RETENTION_SECONDS,'delete_after':stamp+500}
        checkpoint=controls.seal_controls([self.user,pending],[],self.key,self.source,clock=stamp)
        log=[journal.baseline(checkpoint,self.key,self.source,clock=stamp)];root=journal.fingerprint(log[0])
        marker={'_id':'workspace:'+self.workspace['_id'],'kind':'workspace','owner_id':owner,
                'decision_id':'fictional-work','deleted_at':'2026-11-22T00:00:00Z'}
        intent={'operation_id':'1'*32,'operation':'workspace_delete','owner_id':owner,'decision_id':'fictional-work',
                'before':self.user,'after':self.user,'markers':[marker]}
        now=stamp+1000
        def append(kind,data):log.append(journal.append(log,self.key,self.source,root,kind,data,clock=now))
        append('prepare',intent)
        append('commit',{'operation_id':'1'*32,'prepare_sha256':journal.fingerprint(log[-1])})
        account={'_id':'account:'+other,'kind':'account','owner_id':other,'delete_after':pending['delete_after'],
                 'requested_at':pending['delete_requested_at'],'active_purged_at':now,
                 'backup_removal_due':now+controls.RETENTION_SECONDS}
        append('prepare',{'operation_id':'2'*32,'operation':'begin_purge','owner_id':other,'decision_id':None,
            'before':pending,'after':{**pending,'state':'purging'},'markers':[account]})
        pinned_head=journal.fingerprint(log[-1]);inputs=deepcopy((blob,log))
        if not self.db.fixture_manifest.find_one({'_id':self.fixture}):raise RuntimeError('Fictional source ownership missing.')
        self.client.drop_database(self.db.name);self.source_removed=True
        self.assertEqual(self.db.list_collection_names(),[])
        # Any accidental fallback to current Atlas capture fails this drill.
        with patch('backend.app.backup_staging.read_staging',side_effect=AssertionError('Primary is unavailable.')) as primary:
            result=quarantine_plan(blob,archive_key,log,self.key,self.source,root,pinned_head,clock=now)
            primary.assert_not_called()
        self.assertEqual((blob,log),inputs)
        self.assertFalse(result['history_completeness_verified']);self.assertFalse(result['offline_restore_authorized'])
        self.assertFalse(result['primary_database_used']);self.assertFalse(result['live_access_enabled'])
        target=self.client['pdw_restore_test_'+uuid4().hex];reservation=uuid4().hex
        try:
            archive.restore_test_database(target,result['plan'],exercise_owner=reservation)
            self.assertEqual(verify_local_restore(target,result['plan']),1)
            self.assertEqual(target.app_sessions.count_documents({}),0)
            self.assertEqual(target.control_journal_state.count_documents({}),0)
            self.assertEqual(target.decisions.count_documents({'owner_id':other}),0)
            retry=target.users.find_one({'_id':other})
            self.assertEqual(retry['state'],'purging');self.assertEqual(retry['subject'],'fictional|other')
            self.assertEqual(retry['delete_after'],pending['delete_after'])
            self.assertEqual(target.deletion_ledger.find_one({'_id':account['_id']}),account)
            self.assertEqual(target.restore_manifest.find_one({'_id':'quarantine'})['live_access'],False)
        finally:
            if target.restore_manifest.find_one({'_id':'quarantine','exercise_owner':reservation}):
                self.client.drop_database(target.name)
            elif target.list_collection_names():raise RuntimeError('Disposable target ownership not confirmed.')


if __name__=='__main__':unittest.main()

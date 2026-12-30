"""Fictional role backup/restore boundaries; no credentials or network."""
from copy import deepcopy
import builtins
import unittest
from unittest.mock import MagicMock, patch
from bson import ObjectId
from backend.app import backup_archive as archive, backup_capture as capture
from backend.app import backup_controls, control_journal, role_archive, role_records
from backend.app.control_quarantine import quarantine_plan

STAMP=1_795_000_000
KEY=b'k'*32
SOURCE='fictional-role-archive'
OWNER='user_'+'1'*64
OTHER='user_'+'2'*64


def actor(owner=OWNER):
    return dict(format_version='purchie-evidence-record/3',id='maintainer:'+owner,
                kind='authority_actor',revision=1,owner_id=owner,workspace_id=None,refs=[],
                payload=dict(roles=['reviewer','publisher'],active=True,generation=1,label='Fictional',
                             source_keys=[f'fictional-source-{i:02}' for i in range(24)]),
                authority_state='control_only')


def sample(owners=(OWNER,)):
    return dict(users=[{'_id':owner,'state':'active'} for owner in owners],decisions=[],snapshots=[],
                deletion_ledger=[],**role_records.encode_graphs({role_records.APPLICATION_PARTITION:
                                                               [actor(owner) for owner in owners]}))


def controls(users=None,markers=None):
    return dict(source_id=SOURCE,captured_at=STAMP,users=users if users is not None else [{'_id':OWNER,'state':'active'}],
                deletion_ledger=markers or [])


def payload(rows=None):
    return archive.open_archive(archive.seal(rows if rows is not None else sample(),KEY,SOURCE,clock=STAMP),KEY,clock=STAMP)


class RoleArchiveTests(unittest.TestCase):
    def test_roundtrip_and_authenticated_envelope(self):
        rows=sample();before=deepcopy(rows);blob=archive.seal(rows,KEY,SOURCE,clock=STAMP)
        self.assertTrue(blob.startswith(role_archive.MAGIC))
        self.assertEqual(archive.open_archive(blob,KEY,clock=STAMP)['collections'],rows)
        self.assertEqual(rows,before);self.assertNotIn(OWNER.encode(),blob)
        for bad,key in ((blob[:-1]+bytes([blob[-1]^1]),KEY),(blob,b'x'*32),(blob[:-1],KEY)):
            with self.assertRaises(archive.BackupError):archive.open_archive(bad,key,clock=STAMP)

    def test_v1_has_no_role_or_evidence_import_dependency(self):
        original=builtins.__import__
        def guarded(name,*args,**kwargs):
            if 'role_' in name or 'evidence' in name:raise AssertionError('Unexpected dependency')
            return original(name,*args,**kwargs)
        with patch('builtins.__import__',side_effect=guarded):
            blob=archive.seal({name:[] for name in archive.COLLECTIONS},KEY,SOURCE,clock=STAMP)
            self.assertEqual(archive.open_archive(blob,KEY,clock=STAMP)['version'],1)

    def test_expiry_and_current_control_gates_remain_closed(self):
        blob=archive.seal(sample(),KEY,SOURCE,clock=STAMP)
        with self.assertRaises(archive.BackupError):archive.open_archive(blob,KEY,clock=STAMP+archive.RETENTION_SECONDS)
        stale=controls();stale['captured_at']=STAMP-301
        wrong=controls();wrong['source_id']='wrong'
        for current in (stale,wrong):
            with self.assertRaises(archive.BackupError):archive.restore_plan(payload(),current,clock=STAMP)
        for key,source,clock in ((b'short',SOURCE,STAMP),(KEY,'',STAMP),(KEY,SOURCE,float('nan'))):
            with self.assertRaises(archive.BackupError):archive.seal(sample(),key,source,clock=clock)
        with patch.object(archive,'MAX_BYTES',1),self.assertRaises(archive.BackupError):
            archive.seal(sample(),KEY,SOURCE,clock=STAMP)

    def test_unknown_incomplete_and_orphaned_graphs_fail_closed(self):
        malformed=[]
        rows=sample();rows['evidence_records_v3'][0]['_id']='wrong';malformed.append(rows)
        rows=sample();rows['evidence_heads_v3'][0]['digest']='0'*64;malformed.append(rows)
        rows=sample();rows['evidence_heads_v3'][0]['_id']='other-partition';malformed.append(rows)
        rows=sample();rows['evidence_records_v3'].append(deepcopy(rows['evidence_records_v3'][0]));malformed.append(rows)
        rows=sample();rows['future_collection']=[];malformed.append(rows)
        rows=sample();del rows['evidence_heads_v3'];malformed.append(rows)
        rows=sample();rows['users']=[];malformed.append(rows)
        rows=sample();row=actor();row['kind']='source_document'
        rows['evidence_records_v3'][0]['body']=role_records.finite(row).decode();malformed.append(rows)
        for rows in malformed:
            with self.subTest(keys=list(rows)),self.assertRaises(archive.BackupError):
                archive.seal(rows,KEY,SOURCE,clock=STAMP)

    def test_all_restored_actors_require_revalidation_and_new_generation(self):
        source=payload();before=deepcopy(source);plan=archive.restore_plan(source,controls(),clock=STAMP)
        row=role_archive.validate_quarantine(plan)[role_records.APPLICATION_PARTITION][0]
        self.assertEqual(row['owner_id'],OWNER);self.assert_inactive(row)
        self.assertEqual(source,before)

    def assert_inactive(self,row):
        self.assertEqual(row['payload']['roles'],[]);self.assertFalse(row['payload']['active'])
        self.assertEqual((row['revision'],row['payload']['generation']),(2,2))
        self.assertEqual(row['authority_state'],'requires_revalidation')

    def assert_retired(self,plan):
        row=role_archive.validate_quarantine(plan)[role_records.APPLICATION_PARTITION][0]
        self.assertIsNone(row['owner_id']);self.assertNotIn('label',row['payload'])
        self.assertTrue(row['payload']['retired_owner_binding']);self.assert_inactive(row)

    def test_missing_deleted_overdue_and_marked_owners_are_retired(self):
        cases=([],[{'_id':OWNER,'state':'deleted'}],[{'_id':OWNER,'state':'purging'}],
               [{'_id':OWNER,'state':'pending_deletion','delete_after':STAMP}])
        for users in cases:
            with self.subTest(users=users):
                plan=archive.restore_plan(payload(),controls(users),clock=STAMP);self.assert_retired(plan)
                self.assertTrue(any(row['_id']=='account:'+OWNER for row in plan['deletion_ledger']))
        marker={'_id':'account:'+OWNER,'kind':'account','owner_id':OWNER}
        self.assert_retired(archive.restore_plan(payload(),controls(markers=[marker]),clock=STAMP))

    def test_pending_owner_is_inactive_and_suppression_cutoffs_never_extend(self):
        current=controls([{'_id':OWNER,'state':'pending_deletion','delete_after':STAMP+1}])
        plan=archive.restore_plan(payload(),current,clock=STAMP)
        self.assertEqual(role_archive.validate_quarantine(plan)[role_records.APPLICATION_PARTITION][0]['owner_id'],OWNER)
        marker=dict(_id='account:'+OWNER,kind='account',owner_id=OWNER,active_purged_at=STAMP-10,backup_removal_due=STAMP+20)
        rows=sample();rows['deletion_ledger']=[marker]
        later={**marker,'active_purged_at':STAMP,'backup_removal_due':STAMP+30}
        plan=archive.restore_plan(payload(rows),controls(markers=[later]),clock=STAMP)
        self.assertEqual(plan['deletion_ledger'],[marker]);self.assert_retired(plan)

    def test_independent_journal_retains_quarantine_gates(self):
        key=b'c'*32
        checkpoint=backup_controls.seal_controls(controls()['users'],[],key,SOURCE,clock=STAMP)
        records=[control_journal.baseline(checkpoint,key,SOURCE,clock=STAMP)]
        head=control_journal.fingerprint(records[0]);blob=archive.seal(sample(),KEY,SOURCE,clock=STAMP)
        result=quarantine_plan(blob,KEY,records,key,SOURCE,head,head,clock=STAMP+1000)
        role_archive.validate_quarantine(result['plan']);self.assertEqual(result['baseline_captured_at'],STAMP)
        for name in ('history_completeness_verified','offline_restore_authorized','primary_database_used','live_access_enabled'):
            self.assertIs(result[name],False)
        self.assertNotIn('captured_at',result)

    def test_direct_restore_refuses_live_or_suppressed_binding_before_writes(self):
        target=MagicMock();target.name='pdw_restore_test_'+'1'*32
        suppressed=archive.restore_plan(payload(),controls(),clock=STAMP);suppressed['users'][0]['state']='deleted'
        for rows in (sample(),suppressed):
            with self.assertRaises(archive.BackupError):archive.restore_test_database(target,rows)
        target.create_collection.assert_not_called()


class RoleCaptureTests(unittest.TestCase):
    def fixture(self,rows):
        database=MagicMock();db=database.with_options.return_value
        names=(*archive.COLLECTIONS,'evidence_heads_v3','evidence_records_v3')
        collections={name:MagicMock() for name in names};db.__getitem__.side_effect=collections.__getitem__
        for name in names:
            cursor=MagicMock();cursor.__enter__.return_value=cursor;cursor.__iter__.side_effect=lambda name=name:iter(rows[name])
            collections[name].find.return_value.batch_size.return_value.max_time_ms.return_value=cursor
        return database,db,collections

    def test_same_snapshot_without_source_writes_or_objectid_leak(self):
        rows=sample();rows['evidence_records_v3'][0]['_id']=ObjectId()
        before=deepcopy(rows);database,db,collections=self.fixture(rows)
        result=archive.open_archive(capture.capture_archive(database,KEY,SOURCE,clock=STAMP),KEY,clock=STAMP)
        role_archive.validate(result['collections']);self.assertEqual(rows,before)
        self.assertIsInstance(result['collections']['evidence_records_v3'][0]['_id'],str)
        session=database.client.start_session.return_value.__enter__.return_value
        database.client.start_session.assert_called_once_with(snapshot=True)
        for collection in collections.values():collection.find.assert_called_once_with({},session=session)
        self.assertFalse(any(any(verb in str(call) for verb in ('insert','update','delete','drop')) for call in database.mock_calls))

    def test_empty_roles_stay_v1_and_partial_graph_is_not_omitted(self):
        rows={name:[] for name in role_archive.COLLECTIONS};database,db,collections=self.fixture(rows)
        blob=capture.capture_archive(database,KEY,SOURCE,clock=STAMP)
        self.assertTrue(blob.startswith(archive.MAGIC));self.assertEqual(archive.open_archive(blob,KEY,clock=STAMP)['version'],1)
        rows=sample();rows['evidence_heads_v3']=[];database,db,collections=self.fixture(rows)
        with self.assertRaises(archive.BackupError):
            capture.capture_archive(database,KEY,SOURCE,clock=STAMP)

    def test_role_read_failure_never_returns_partial_v1(self):
        rows=sample();database,db,collections=self.fixture(rows)
        collections['evidence_records_v3'].find.side_effect=RuntimeError('private provider detail')
        with self.assertRaises(archive.BackupError) as raised:capture.capture_archive(database,KEY,SOURCE,clock=STAMP)
        self.assertNotIn('private',str(raised.exception))


if __name__=='__main__':unittest.main()

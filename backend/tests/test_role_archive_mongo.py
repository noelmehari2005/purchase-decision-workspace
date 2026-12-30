"""Opt-in fictional role archive trial on the dedicated local replica set."""
from contextlib import contextmanager
from copy import deepcopy
from uuid import uuid4

from pymongo import MongoClient, monitoring

from backend.app import backup_archive as archive, backup_capture as capture, backup_recovery as recovery
from backend.app import role_archive, role_records
from backend.tests.test_role_archive import STAMP, KEY, SOURCE, OWNER, OTHER, actor, controls
from backend.tests.test_role_records_mongo import RoleMongoFixture, ROLE_URI


class SnapshotCommands(monitoring.CommandListener):
    def __init__(self,database):self.database=database;self.finds=[]
    def started(self,event):
        if event.database_name==self.database and event.command_name=='find':
            self.finds.append(deepcopy(dict(event.command)))
    def succeeded(self,event):pass
    def failed(self,event):pass


class RoleArchiveMongoTests(RoleMongoFixture):
    def source_rows(self):
        return {name:list(self.db[name].find({}).sort('_id',1)) for name in self.db.list_collection_names()}

    def capture(self):
        return capture.capture_archive(self.db,KEY,SOURCE,clock=STAMP)

    @contextmanager
    def target(self,plan):
        name='pdw_restore_test_'+uuid4().hex;owner=uuid4().hex;target=self.client[name]
        if target.list_collection_names():raise RuntimeError('Fictional restore fixture collision.')
        try:
            archive.restore_test_database(target,plan,exercise_owner=owner)
            yield target
        finally:
            marker=target.restore_manifest.find_one({'_id':'quarantine','exercise_owner':owner,'live_access':False})
            if marker is None:raise RuntimeError('Fictional restore ownership was not confirmed for cleanup.')
            self.client.drop_database(name)
        self.assertNotIn(name,self.client.list_database_names())

    def test_empty_role_collections_capture_v1_without_source_changes(self):
        self.db.users.insert_one({'_id':OWNER,'state':'active'});before=self.source_rows()
        blob=self.capture();loaded=archive.open_archive(blob,KEY,clock=STAMP)
        self.assertTrue(blob.startswith(archive.MAGIC));self.assertEqual(loaded['version'],1)
        self.assertEqual(set(loaded['collections']),set(archive.COLLECTIONS))
        self.assertEqual(before,self.source_rows())

    def test_actual_snapshot_capture_and_inactive_quarantine_roundtrip(self):
        self.db.users.insert_many([{'_id':owner,'state':'active'} for owner in (OWNER,OTHER)])
        self.db.app_sessions.insert_one({'_id':'fictional-session','owner_id':OWNER})
        self.seed_roles([actor(),actor(OTHER)]);before=self.source_rows()
        listener=SnapshotCommands(self.db.name)
        with MongoClient(ROLE_URI,event_listeners=[listener],serverSelectionTimeoutMS=5000,timeoutMS=15_000) as client:
            blob=capture.capture_archive(client[self.db.name],KEY,SOURCE,clock=STAMP)
        self.assertEqual([cmd['find'] for cmd in listener.finds],
                         [*archive.COLLECTIONS,'evidence_heads_v3','evidence_records_v3'])
        sessions=[cmd['lsid'] for cmd in listener.finds]
        self.assertTrue(all(session==sessions[0] for session in sessions))
        self.assertTrue(all(cmd.get('readConcern',{}).get('level')=='snapshot' for cmd in listener.finds))
        later_times=[cmd['readConcern'].get('atClusterTime') for cmd in listener.finds[1:]]
        self.assertTrue(later_times[0] is not None and all(stamp==later_times[0] for stamp in later_times))
        loaded=archive.open_archive(blob,KEY,clock=STAMP)
        current=controls([{'_id':OWNER,'state':'active'},{'_id':OTHER,'state':'deleted'}])
        plan=archive.restore_plan(loaded,current,clock=STAMP)
        with self.target(plan) as target:
            self.assertEqual(recovery.verify_local_restore(target,plan),0)
            rows=role_archive.validate_quarantine({name:list(target[name].find({})) for name in role_archive.COLLECTIONS})
            actors=rows[role_records.APPLICATION_PARTITION]
            self.assertTrue(all(not row['payload']['active'] and row['payload']['roles']==[] for row in actors))
            self.assertTrue(all(row['revision']==2 and row['payload']['generation']==2 for row in actors))
            self.assertIsNone(next(row for row in actors if row['id']=='maintainer:'+OTHER)['owner_id'])
            self.assertFalse(target.app_sessions.count_documents({}));self.assertFalse(target.login_flows.count_documents({}))
            self.assertFalse(target.control_journal_state.count_documents({}))
            self.assertFalse(target.restore_manifest.find_one({'_id':'quarantine'})['live_access'])
        self.assertEqual(before,self.source_rows())

    def test_capture_refuses_future_graph_and_missing_account_without_source_writes(self):
        self.db.users.insert_one({'_id':OWNER,'state':'active'});self.seed_roles([actor()])
        future=actor();future['kind']='future_private_record'
        self.db.evidence_records_v3.update_one({}, {'$set':{'body':role_records.finite(future).decode()}})
        self.db.evidence_heads_v3.update_one({}, {'$set':{'digest':role_records.sha([future])}})
        before=self.source_rows()
        with self.assertRaises(archive.BackupError):self.capture()
        self.assertEqual(before,self.source_rows())
        self.db.evidence_records_v3.update_one({}, {'$set':{'body':role_records.finite(actor()).decode()}})
        self.db.evidence_heads_v3.update_one({}, {'$set':{'digest':role_records.sha([actor()])}})
        self.db.users.delete_many({});before=self.source_rows()
        with self.assertRaises(archive.BackupError):self.capture()
        self.assertEqual(before,self.source_rows())

    def test_verification_refuses_tampered_rows_and_missing_unique_index(self):
        self.db.users.insert_one({'_id':OWNER,'state':'active'});self.seed_roles([actor()])
        loaded=archive.open_archive(self.capture(),KEY,clock=STAMP)
        plan=archive.restore_plan(loaded,controls(),clock=STAMP);before=self.source_rows()
        with self.target(plan) as target:
            self.assertEqual(recovery.verify_local_restore(target,plan),0)
            target.evidence_records_v3.update_one({}, {'$set':{'body':'{}'}})
            with self.assertRaises(archive.BackupError):recovery.verify_local_restore(target,plan)
            expected=plan['evidence_records_v3'][0]
            target.evidence_records_v3.replace_one({'_id':expected['_id']},deepcopy(expected))
            target.evidence_records_v3.drop_index([('partition',1),('record_id',1)])
            with self.assertRaises(archive.BackupError):recovery.verify_local_restore(target,plan)
        self.assertEqual(before,self.source_rows())

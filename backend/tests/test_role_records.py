"""Fictional role graphs and offline transaction model; no database/network use."""
from copy import deepcopy
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from bson import ObjectId
from backend.app import role_records as R


def actor(owner='owner-a', ident=None):
    return dict(format_version=R.VERSION, id=ident or 'maintainer:'+owner,
                kind='authority_actor', revision=1, owner_id=owner, workspace_id=None,
                refs=[], authority_state='control_only', payload=dict(
                    roles=['reviewer', 'publisher'], active=True, generation=1,
                    label='Fictional operator', source_keys=[f'fictional-source-{i:02}' for i in range(24)]))


def raw_graph(rows):
    return dict(evidence_heads_v3=[dict(_id=R.APPLICATION_PARTITION, generation=0, digest=R.sha(rows))],
                evidence_records_v3=[dict(_id=ObjectId(), partition=R.APPLICATION_PARTITION,
                    record_id=row['id'], body=R.finite(row).decode()) for row in rows])


class Cursor(list):
    def limit(self, count):
        return Cursor(self[:count])
    def max_time_ms(self, value):
        return self


class Collection:
    def __init__(self, db, name):
        self.db, self.name = db, name
    def find(self, query, session=None):
        self.db.reads.append((self.name, query, session))
        return Cursor(deepcopy(self.db.data[self.name]))
    def update_one(self, query, update, session=None):
        self.db.writes.append((self.name, 'update', query, session))
        if self.db.fail_cas:
            return SimpleNamespace(matched_count=0)
        row = next((r for r in self.db.data[self.name] if all(r.get(k)==v for k,v in query.items())), None)
        if row is None:
            return SimpleNamespace(matched_count=0)
        row.update(update['$set'])
        for key, value in update['$inc'].items():
            row[key] += value
        return SimpleNamespace(matched_count=1)
    def replace_one(self, query, replacement, session=None):
        self.db.writes.append((self.name, 'replace', query, session))
        if self.db.fail_replace:
            raise RuntimeError('fictional database failure')
        for i, row in enumerate(self.db.data[self.name]):
            if all(row.get(k)==v for k,v in query.items()):
                self.db.data[self.name][i] = deepcopy(replacement)
                return SimpleNamespace(matched_count=1)
        return SimpleNamespace(matched_count=0)


class Transaction:
    def __init__(self, session, options):
        self.session, self.options = session, options
    def __enter__(self):
        self.before = deepcopy(self.session.db.data)
        self.session.in_transaction = True
        self.session.db.transaction_options = self.options
        return self
    def __exit__(self, kind, error, trace):
        self.session.in_transaction = False
        if kind:
            self.session.db.data = self.before
        return False


class Session:
    def __init__(self, db):
        self.db, self.in_transaction = db, False
    def __enter__(self):
        return self
    def __exit__(self, *args):
        return False
    def start_transaction(self, **options):
        return Transaction(self, options)


class Database:
    def __init__(self, rows=()):
        self.data = raw_graph(list(rows)) if rows else {name:[] for name in R.COLLECTIONS}
        self.reads, self.writes, self.sessions = [], [], []
        self.fail_cas = self.fail_replace = False
        self.client = self
    def __getitem__(self, name):
        return Collection(self, name)
    def with_options(self, **options):
        self.read_options = options
        return self
    def start_session(self, **options):
        session = Session(self)
        self.sessions.append((options, session))
        return session


class RoleGraphTests(unittest.TestCase):
    def test_canonical_encoding_matches_existing_contract(self):
        self.assertEqual(b'{"a":1,"z":"\\u00e9"}', R.finite({'z':'é','a':1}))
        self.assertEqual('4f53cda18c2baa0c0354bb5f9a3ecbe5ed12ab4d8e11ba873c2f11161202b945', R.sha([]))
        for value in (float('nan'), float('inf'), object()):
            with self.subTest(value=type(value)), self.assertRaises(R.RoleRecordError):
                R.finite(value)

    def test_graph_live_and_archive_ids_and_no_mutation(self):
        row = actor(); live = raw_graph([row]); before = deepcopy(live)
        self.assertEqual({R.APPLICATION_PARTITION:[row]}, R.graphs(live))
        self.assertEqual(before, live)
        with self.assertRaises(R.RoleRecordError): R.graphs(live,archive=True)
        archive = R.encode_graphs({R.APPLICATION_PARTITION:[row]})
        self.assertEqual([row], R.graphs(archive,archive=True)[R.APPLICATION_PARTITION])
        self.assertEqual(R.sha([R.APPLICATION_PARTITION,row['id']]), archive['evidence_records_v3'][0]['_id'])

    def test_empty_and_prepared_empty_are_distinct(self):
        self.assertEqual({}, R.graphs({name:[] for name in R.COLLECTIONS}))
        self.assertEqual({R.APPLICATION_PARTITION:[]}, R.graphs(R.encode_graphs({R.APPLICATION_PARTITION:[]})))
        self.assertEqual({name:[] for name in R.COLLECTIONS}, R.encode_graphs({}))

    def test_retirement_is_owner_scoped_atomic_and_idempotent(self):
        rows = [actor(), actor('owner-b')]; before = deepcopy(rows)
        after = R.retire(rows,'owner-a'); retired = after[0]
        self.assertEqual(before, rows); self.assertEqual(rows[1], after[1])
        self.assertIsNone(retired['owner_id']); self.assertNotIn('label',retired['payload'])
        self.assertEqual([],retired['payload']['roles']); self.assertFalse(retired['payload']['active'])
        self.assertTrue(retired['payload']['retired_owner_binding'])
        self.assertEqual(2,retired['revision']); self.assertEqual(2,retired['payload']['generation'])
        self.assertEqual(rows[0]['payload']['source_keys'],retired['payload']['source_keys'])
        self.assertEqual('requires_revalidation',retired['authority_state'])
        self.assertEqual(after,R.retire(after,'owner-a'))

    def test_unknown_versions_kinds_scopes_and_payloads_fail(self):
        changes = [dict(format_version='future'),dict(kind='workspace'),dict(workspace_id='private'),
                   dict(refs=[{'relation':'actor','target':'x'}]),dict(revision=True),dict(owner_id=None),
                   dict(authority_state='active')]
        for change in changes:
            row=actor();row.update(change)
            with self.subTest(change=change), self.assertRaises(R.RoleRecordError):R.graphs(raw_graph([row]))
        payloads = [dict(roles=['admin']),dict(roles=['reviewer','reviewer']),dict(generation=True),
                    dict(active=1),dict(source_keys=['z','a']),dict(source_keys=['a','a']),
                    dict(source_keys=['']),dict(source_keys=['x']*257),dict(unknown=True)]
        for change in payloads:
            row=actor();row['payload'].update(change)
            with self.subTest(change=change), self.assertRaises(R.RoleRecordError):R.graphs(raw_graph([row]))
        row=actor();row['payload'].pop('source_keys')
        with self.assertRaises(R.RoleRecordError):R.graphs(raw_graph([row]))

    def test_missing_orphan_other_partition_duplicate_and_manifest_tamper_fail(self):
        data=raw_graph([actor()]); variants=[]
        bad=deepcopy(data);bad['evidence_heads_v3']=[];variants.append(bad)
        bad=deepcopy(data);bad['evidence_heads_v3'][0]['_id']='other';variants.append(bad)
        bad=deepcopy(data);bad['evidence_heads_v3'][0]['digest']='0'*64;variants.append(bad)
        bad=deepcopy(data);bad['evidence_heads_v3'][0]['generation']=True;variants.append(bad)
        bad=deepcopy(data);bad['evidence_heads_v3']*=2;variants.append(bad)
        bad=deepcopy(data);bad['evidence_records_v3'][0]['partition']='other';variants.append(bad)
        bad=deepcopy(data);bad['evidence_records_v3'][0]['record_id']='wrong';variants.append(bad)
        bad=deepcopy(data);bad['evidence_records_v3']*=2;variants.append(bad)
        bad=deepcopy(data);bad['unexpected']=[];variants.append(bad)
        for bad in variants:
            with self.subTest(data=bad.keys()), self.assertRaises(R.RoleRecordError):R.graphs(bad)

    def test_noncanonical_malformed_json_and_record_bounds_fail(self):
        for body in ('{', 'null', '{"id":"one","id":"two"}', '\ud800', R.finite(actor()).decode()+' '):
            data=raw_graph([actor()]);data['evidence_records_v3'][0]['body']=body
            with self.subTest(body=body[:12]), self.assertRaises(R.RoleRecordError):R.graphs(data)
        with patch.object(R,'MAX_RECORDS',0), self.assertRaises(R.RoleRecordError):R.graphs(raw_graph([actor()]))
        with patch.object(R,'MAX_RECORD_BYTES',5), self.assertRaises(R.RoleRecordError):R.graphs(raw_graph([actor()]))
        row=actor();row['revision']=R.MAX_REVISION
        with self.assertRaises(R.RoleRecordError):R.retire([row],'owner-a')


class RoleTransactionTests(unittest.TestCase):
    def test_cleanup_updates_head_and_exact_documents_in_one_transaction(self):
        db=Database([actor(),actor('owner-b')]);before=deepcopy(db.data)
        R.cleanup_database(db,'owner-a')
        rows=R.graphs(db.data)[R.APPLICATION_PARTITION]
        self.assertIsNone(rows[0]['owner_id']);self.assertEqual(actor('owner-b'),rows[1])
        self.assertEqual(1,db.data['evidence_heads_v3'][0]['generation'])
        self.assertEqual(before['evidence_records_v3'][0]['_id'],db.data['evidence_records_v3'][0]['_id'])
        session=db.sessions[0][1]
        self.assertTrue(all(read[2] is session for read in db.reads))
        self.assertTrue(all(write[3] is session for write in db.writes))
        self.assertEqual('snapshot',db.transaction_options['read_concern'].level)
        self.assertEqual({'w':'majority'},db.transaction_options['write_concern'].document)
        unchanged=deepcopy(db.data);size=len(db.writes);R.cleanup_database(db,'owner-a')
        self.assertEqual(unchanged,db.data);self.assertEqual(size,len(db.writes))

    def test_failed_cas_and_record_write_roll_back_everything(self):
        for failure in ('fail_cas','fail_replace'):
            db=Database([actor()]);before=deepcopy(db.data);setattr(db,failure,True)
            with self.subTest(failure=failure),self.assertRaises((R.RoleRecordError,RuntimeError)):
                R.cleanup_database(db,'owner-a')
            self.assertEqual(before,db.data)

    def test_supplied_session_must_be_transaction_and_is_not_replaced(self):
        db=Database([actor()]);session=Session(db)
        with self.assertRaises(R.RoleRecordError):R.cleanup_database(db,'owner-a',session=session)
        with session.start_transaction():R.cleanup_database(db,'owner-a',session=session)
        self.assertEqual([],db.sessions)
        self.assertTrue(all(write[3] is session for write in db.writes))

    def test_read_guards_use_single_primary_snapshot_and_detect_inactive_owned_roles(self):
        row=actor();row['payload'].update(roles=[],active=False)
        db=Database([row]);self.assertTrue(R.private_records_exist(db,'owner-a'))
        self.assertEqual({'snapshot':True},db.sessions[0][0])
        self.assertTrue(all(read[2] is db.sessions[0][1] for read in db.reads))
        R.cleanup_database(db,'owner-a');self.assertFalse(R.private_records_exist(db,'owner-a'))
        R.assert_supported_database(db)

    def test_empty_is_no_setup_and_unsupported_never_reports_empty_or_mutates(self):
        db=Database();R.cleanup_database(db,'owner-a');self.assertEqual([],db.writes)
        self.assertFalse(R.private_records_exist(db,'owner-a'))
        row=actor();row['kind']='future_private_record';db.data=raw_graph([row]);before=deepcopy(db.data)
        for operation in (lambda:R.cleanup_database(db,'owner-a'),lambda:R.private_records_exist(db,'owner-a'),
                          lambda:R.assert_supported_database(db)):
            with self.assertRaises(R.RoleRecordError):operation()
        self.assertEqual(before,db.data);self.assertEqual([],db.writes)

    def test_live_capture_stops_at_byte_bound_before_accumulating_entire_graph(self):
        db=Database([actor()]);before=deepcopy(db.data)
        with patch.object(R,'MAX_EXPORT_BYTES',10),self.assertRaises(R.RoleRecordError):
            R.cleanup_database(db,'owner-a')
        self.assertEqual(before,db.data);self.assertEqual([],db.writes)

    def test_bad_cleanup_owner_is_rejected_before_storage(self):
        db=Database()
        with self.assertRaises(R.RoleRecordError):R.cleanup_database(db,'')
        self.assertEqual([],db.reads);self.assertEqual([],db.sessions)


if __name__=='__main__':unittest.main()

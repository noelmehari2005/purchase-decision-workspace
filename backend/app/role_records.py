"""Role-only lifecycle support; no initialization, grants or routes.

Future evidence graphs require a separate lifecycle release before cleanup.
"""
from copy import deepcopy
import hashlib
import json
import re
from bson import BSON, ObjectId
from pymongo import ReadPreference
from pymongo.read_concern import ReadConcern
from pymongo.write_concern import WriteConcern

APPLICATION_PARTITION = 'purchie-application-evidence-v1'
COLLECTIONS = ('evidence_records_v3', 'evidence_heads_v3')
VERSION = 'purchie-evidence-record/3'
MAX_RECORDS = 10_000
MAX_EXPORT_BYTES = 20_000_000
MAX_RECORD_BYTES = 2_000_000
MAX_REVISION = 2_147_483_647
ENVELOPE = {'format_version', 'id', 'kind', 'revision', 'owner_id',
            'workspace_id', 'refs', 'payload', 'authority_state'}
PAYLOAD = {'roles', 'active', 'generation', 'source_keys', 'label', 'retired_owner_binding'}


class RoleRecordError(ValueError):
    pass


def finite(value):
    try:
        encoded = json.dumps(value, sort_keys=True, allow_nan=False, separators=(',', ':')).encode()
    except (ValueError, TypeError, OverflowError, RecursionError):
        raise RoleRecordError('Finite bounded role JSON required.') from None
    if len(encoded) > MAX_EXPORT_BYTES:
        raise RoleRecordError('Role graph byte bound exceeded.')
    return encoded


def sha(value):
    return hashlib.sha256(finite(value)).hexdigest()


def _text(value, maximum=160):
    return type(value) is str and 0 < len(value) <= maximum and value == value.strip()


def _positive(value):
    return type(value) is int and 0 < value <= MAX_REVISION


def _rows(records):
    if type(records) is not list or len(records) > MAX_RECORDS:
        raise RoleRecordError('Bounded role record list required.')
    finite(records)
    seen = set()
    for row in records:
        if type(row) is not dict or set(row) != ENVELOPE:
            raise RoleRecordError('Exact role record envelope required.')
        if (row['format_version'] != VERSION or row['kind'] != 'authority_actor'
                or not _text(row['id']) or row['id'] in seen
                or not _positive(row['revision']) or row['workspace_id'] is not None
                or type(row['refs']) is not list or row['refs'] != []
                or row['authority_state'] not in ('historical', 'unreviewed', 'requires_revalidation', 'control_only')):
            raise RoleRecordError('Unsupported role record identity or scope.')
        seen.add(row['id'])
        payload = row['payload']
        if (type(payload) is not dict or not {'roles', 'active', 'generation', 'source_keys'} <= set(payload)
                or not set(payload) <= PAYLOAD):
            raise RoleRecordError('Exact source-scoped role payload required.')
        roles, keys = payload['roles'], payload['source_keys']
        if (type(roles) is not list or len(roles) > 2
                or any(type(role) is not str or role not in ('reviewer', 'publisher') for role in roles)
                or len(set(roles)) != len(roles) or type(payload['active']) is not bool
                or not _positive(payload['generation']) or type(keys) is not list or len(keys) > 256
                or any(not _text(key) for key in keys) or keys != sorted(set(keys))):
            raise RoleRecordError('Bounded source-scoped role state required.')
        if 'label' in payload and not _text(payload['label']):
            raise RoleRecordError('Bounded role label required.')
        if 'retired_owner_binding' in payload and type(payload['retired_owner_binding']) is not bool:
            raise RoleRecordError('Typed retired role binding required.')
        if row['owner_id'] is None:
            if (payload.get('retired_owner_binding') is not True or roles or payload['active']
                    or 'label' in payload or row['authority_state'] != 'requires_revalidation'):
                raise RoleRecordError('Unbound roles must be retired.')
        elif not _text(row['owner_id']) or payload.get('retired_owner_binding') is True:
            raise RoleRecordError('Bounded current role owner required.')
        if len(finite(row)) > MAX_RECORD_BYTES:
            raise RoleRecordError('Role record byte bound exceeded.')
    return sorted(deepcopy(records), key=lambda row: row['id'])


def graphs(collections, *, archive=False):
    """Validate both complete collections, including orphan/other partitions."""
    if type(collections) is not dict or set(collections) != set(COLLECTIONS):
        raise RoleRecordError('Both exact role collections required.')
    docs, heads = (collections[name] for name in COLLECTIONS)
    if (type(docs) is not list or type(heads) is not list
            or len(docs) > MAX_RECORDS or len(heads) > 1):
        raise RoleRecordError('Role collection bounds exceeded.')
    if not heads and not docs:
        return {}
    if len(heads) != 1:
        raise RoleRecordError('Role manifest required.')
    head = heads[0]
    if (type(head) is not dict or set(head) != {'_id', 'generation', 'digest'}
            or head['_id'] != APPLICATION_PARTITION or type(head['generation']) is not int
            or not 0 <= head['generation'] < 2**63
            or type(head['digest']) is not str or re.fullmatch('[0-9a-f]{64}', head['digest']) is None):
        raise RoleRecordError('Unsupported role manifest.')
    rows, document_ids, record_ids = [], set(), set()
    body_bytes = 0
    for doc in docs:
        if (type(doc) is not dict or set(doc) != {'_id', 'partition', 'record_id', 'body'}
                or doc['partition'] != APPLICATION_PARTITION or not _text(doc['record_id'])
                or type(doc['_id']) not in (str, ObjectId) or doc['_id'] in document_ids
                or type(doc['_id']) is str and not _text(doc['_id'])
                or doc['record_id'] in record_ids or type(doc['body']) is not str):
            raise RoleRecordError('Unsupported or duplicate role storage row.')
        if archive and doc['_id'] != sha([APPLICATION_PARTITION, doc['record_id']]):
            raise RoleRecordError('Deterministic role archive identity required.')
        try:
            size = len(doc['body'].encode())
        except UnicodeError:
            raise RoleRecordError('Malformed role JSON encoding.') from None
        body_bytes += size
        if body_bytes > MAX_EXPORT_BYTES or size > MAX_RECORD_BYTES:
            raise RoleRecordError('Role storage byte bound exceeded.')
        try:
            row = json.loads(doc['body'])
        except (ValueError, TypeError, RecursionError):
            raise RoleRecordError('Malformed role JSON.') from None
        if type(row) is not dict or row.get('id') != doc['record_id'] or finite(row).decode() != doc['body']:
            raise RoleRecordError('Canonical role storage identity required.')
        document_ids.add(doc['_id'])
        record_ids.add(doc['record_id'])
        rows.append(row)
    rows = _rows(rows)
    if head['digest'] != sha(rows):
        raise RoleRecordError('Role manifest digest mismatch.')
    return {APPLICATION_PARTITION: rows}


def encode_graphs(partitions):
    if type(partitions) is not dict or not set(partitions) <= {APPLICATION_PARTITION}:
        raise RoleRecordError('Fixed role partition required.')
    result = {name: [] for name in COLLECTIONS}
    for partition, records in partitions.items():
        rows = _rows(records)
        result['evidence_heads_v3'].append({'_id': partition, 'generation': 0, 'digest': sha(rows)})
        result['evidence_records_v3'] += [
            {'_id': sha([partition, row['id']]), 'partition': partition,
             'record_id': row['id'], 'body': finite(row).decode()} for row in rows]
    return result


def retire(rows, owner):
    if not _text(owner):
        raise RoleRecordError('Bounded retirement owner required.')
    result = _rows(rows)
    for row in result:
        if row['owner_id'] != owner:
            continue
        row['owner_id'] = None
        row['payload'].update(roles=[], active=False, generation=row['payload']['generation'] + 1,
                              retired_owner_binding=True)
        row['payload'].pop('label', None)
        row['revision'] += 1
        row['authority_state'] = 'requires_revalidation'
    return _rows(result)


def _read(database, session):
    collections = {}
    total_bytes = 0
    for name in COLLECTIONS:
        collections[name] = []
        bound = MAX_RECORDS if name == 'evidence_records_v3' else 1
        cursor = database[name].find({}, session=session).limit(bound + 1).max_time_ms(5000)
        for document in cursor:
            # Bound accumulation before the complete manifest validation. BSON
            # bounds include malformed/unknown fields, not just the JSON body.
            try:
                total_bytes += len(BSON.encode(document)) + 32
            except Exception:
                raise RoleRecordError('Malformed role storage document.') from None
            if total_bytes > MAX_EXPORT_BYTES or len(collections[name]) >= bound:
                raise RoleRecordError('Role storage capture bounds exceeded.')
            collections[name].append(document)
    return collections, graphs(collections)


def _snapshot(database, inspect):
    with database.client.start_session(snapshot=True) as session:
        return inspect(database.with_options(read_preference=ReadPreference.PRIMARY), session)


def assert_supported_database(database, *, session=None):
    """Guard workspace cleanup until support for any future graph is deployed."""
    if session is not None:
        _read(database, session)
    else:
        _snapshot(database, lambda db, active: _read(db, active))


def private_records_exist(database, owner, *, session=None):
    if not _text(owner):
        raise RoleRecordError('Bounded role owner required.')
    def inspect(db, active):
        _, partitions = _read(db, active)
        return any(row['owner_id'] == owner for rows in partitions.values() for row in rows)
    return inspect(database, session) if session is not None else _snapshot(database, inspect)


def cleanup_database(database, owner, *, session=None):
    """Retire roles in the caller's transaction or one owned transaction."""
    if not _text(owner):
        raise RoleRecordError('Bounded retirement owner required.')
    def mutate(active):
        if not active.in_transaction:
            raise RoleRecordError('Role cleanup requires a transaction.')
        collections, partitions = _read(database, active)
        if not partitions:
            return
        before = partitions[APPLICATION_PARTITION]
        after = retire(before, owner)
        if after == before:
            return
        head = collections['evidence_heads_v3'][0]
        if head['generation'] == 2**63 - 1:
            raise RoleRecordError('Role storage generation exhausted.')
        changed = database['evidence_heads_v3'].update_one(
            {'_id': APPLICATION_PARTITION, 'generation': head['generation'], 'digest': head['digest']},
            {'$set': {'digest': sha(after)}, '$inc': {'generation': 1}}, session=active)
        if changed.matched_count != 1:
            raise RoleRecordError('Role manifest changed; retry cleanup.')
        original = {row['id']: row for row in before}
        documents = {doc['record_id']: doc for doc in collections['evidence_records_v3']}
        for row in after:
            if row == original[row['id']]:
                continue
            doc = documents[row['id']]
            changed = database['evidence_records_v3'].replace_one(
                {'_id': doc['_id'], 'partition': APPLICATION_PARTITION, 'record_id': row['id']},
                {**doc, 'body': finite(row).decode()}, session=active)
            if changed.matched_count != 1:
                raise RoleRecordError('Role record changed; retry cleanup.')
    if session is not None:
        return mutate(session)
    with database.client.start_session() as active:
        with active.start_transaction(read_concern=ReadConcern('snapshot'),
                                      write_concern=WriteConcern('majority'),
                                      read_preference=ReadPreference.PRIMARY):
            return mutate(active)

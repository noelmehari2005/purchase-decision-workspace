"""Role-only v2 archives; every restore remains an inactive quarantine.

A later evidence graph needs its own lifecycle and archive release, rather
than an omission fallback in this fixed account-role ledger.
"""
from copy import deepcopy
import secrets
import time

from bson import BSON
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from . import backup_archive as V1
from . import role_records as roles

MAGIC=b'PDWBACKUP2\0'
ROLE_COLLECTIONS=('evidence_records_v3','evidence_heads_v3')
COLLECTIONS=(*V1.COLLECTIONS,*ROLE_COLLECTIONS)


def validate(collections):
    if (not isinstance(collections,dict) or set(collections)!=set(COLLECTIONS) or
            any(not isinstance(rows,list) or len(rows)>V1.MAX_ROWS for rows in collections.values())):
        raise V1.BackupError('Exact bounded role archive collections required.')
    V1.validate_collections({name:collections[name] for name in V1.COLLECTIONS})
    try:
        partitions=roles.graphs({name:collections[name] for name in ROLE_COLLECTIONS},archive=True)
        owners={row['_id'] for row in collections['users']}
        if any(row['owner_id'] is not None and row['owner_id'] not in owners
               for rows in partitions.values() for row in rows):
            raise V1.BackupError('Role archive owner is missing.')
        return partitions
    except roles.RoleRecordError:
        raise V1.BackupError('Invalid role archive graph.') from None


def validate_quarantine(collections):
    partitions=validate(collections)
    blocked={row['_id'] for row in collections['users'] if row['state'] in ('deleted','purging')}
    blocked.update(row['owner_id'] for row in collections['deletion_ledger'] if row['kind']=='account')
    if any(row['payload']['active'] is not False or row['payload']['roles'] or
           row['authority_state']!='requires_revalidation' or row['owner_id'] in blocked
           for rows in partitions.values() for row in rows):
        raise V1.BackupError('Restored role records must be inactive and require revalidation.')
    return partitions


def seal(collections,key,source_id,clock=None):
    stamp=time.time() if clock is None else clock
    validate(collections)
    if (not isinstance(key,bytes) or len(key)!=32 or not isinstance(source_id,str) or
            not source_id or not V1.finite(stamp)):
        raise V1.BackupError('Invalid role archive key, source or timestamp.')
    payload=dict(version=2,source_id=source_id,created_at=stamp,
                 expires_at=stamp+V1.RETENTION_SECONDS,collections=collections)
    raw=BSON.encode(payload)
    if len(raw)>V1.MAX_BYTES:raise V1.BackupError('Role archive byte bound exceeded.')
    nonce=secrets.token_bytes(12)
    return MAGIC+nonce+AESGCM(key).encrypt(nonce,raw,MAGIC)


def open_archive(blob,key,clock=None):
    stamp=time.time() if clock is None else clock
    if (not isinstance(blob,bytes) or not blob.startswith(MAGIC) or
            not len(MAGIC)+28<=len(blob)<=V1.MAX_BYTES+len(MAGIC)+28 or
            not isinstance(key,bytes) or len(key)!=32):
        raise V1.BackupError('Invalid role archive envelope or key.')
    try:
        start=len(MAGIC)
        payload=BSON(AESGCM(key).decrypt(blob[start:start+12],blob[start+12:],MAGIC)).decode()
    except Exception:
        raise V1.BackupError('Role archive authentication or decoding failed.') from None
    if (set(payload)!={'version','source_id','created_at','expires_at','collections'} or
            type(payload['version']) is not int or payload['version']!=2 or
            not isinstance(payload['source_id'],str) or not payload['source_id'] or
            not all(V1.finite(value) for value in (stamp,payload['created_at'],payload['expires_at'])) or
            payload['created_at']>stamp+30 or payload['expires_at']!=payload['created_at']+V1.RETENTION_SECONDS or
            stamp>=payload['expires_at']):
        raise V1.BackupError('Role archive version or validity rejected.')
    validate(payload['collections'])
    return payload


def quarantine(payload,current,stamp):
    partitions=validate(payload['collections'])
    base={**payload,'version':1,'collections':{name:payload['collections'][name] for name in V1.COLLECTIONS}}
    # The established current controls retain their suppression deadlines and
    # pending-provider retry state. No restore can restore captured authority.
    legacy=V1._suppression_plan(base,current,stamp)
    suppressed={row['owner_id'] for row in legacy['deletion_ledger'] if row['kind']=='account'}
    allowed={row['_id'] for row in legacy['users']
             if row['state'] not in ('deleted','purging') and row['_id'] not in suppressed}
    try:
        for partition,rows in partitions.items():
            original={row['id']:deepcopy(row) for row in rows}
            for owner in {row['owner_id'] for row in rows if row['owner_id'] is not None} - allowed:
                rows=roles.retire(rows,owner)
            for row in rows:
                # Retirement advances its generation; other restored actors
                # advance once here, including already-inactive captured roles.
                if row['revision']==original[row['id']]['revision']:
                    row['revision']+=1
                    row['payload']['generation']+=1
                row['payload']['roles']=[]
                row['payload']['active']=False
                row['authority_state']='requires_revalidation'
            partitions[partition]=rows
        result={**legacy,**roles.encode_graphs(partitions)}
        validate_quarantine(result)
        return result
    except roles.RoleRecordError:
        raise V1.BackupError('Role quarantine could not be validated.') from None

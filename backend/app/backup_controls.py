"""Minimal encrypted control checkpoints. Not an offline restore authority.

A checkpoint records what one consistent source snapshot saw. It cannot prove
that no later deletion occurred. No hosted route, journal, upload, mutation hook
or automatic recovery is enabled by this module.
"""
from copy import deepcopy
from datetime import datetime
import secrets
import time

from bson import BSON
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import pymongo
from pymongo import ReadPreference

from .backup_archive import BackupError, finite, validate_marker

MAGIC=b'PDWCONTROL1\0'
MAX_BYTES=1024*1024
MAX_ROWS=10_000
RETENTION_SECONDS=30*86400
FRESH_SECONDS=300
USER_FIELDS=('_id','state','delete_after','delete_requested_at','deletion_id','restored_at','subject')
MARKER_FIELDS=('_id','kind','owner_id','decision_id','deleted_at','active_purged_at',
               'backup_removal_due','delete_after','requested_at','completed_at')


def _identifier(value):
    return isinstance(value,str) and 0<len(value)<=1024 and '\0' not in value


def _config(key,source_id,stamp):
    if not isinstance(key,bytes) or len(key)!=32 or not _identifier(source_id) or not finite(stamp):
        raise BackupError('Control checkpoint configuration rejected.')


def _validate(users,markers):
    for rows in (users,markers):
        if not isinstance(rows,list) or len(rows)>MAX_ROWS:
            raise BackupError('Control checkpoint row bounds exceeded.')
        ids=set()
        for row in rows:
            if not isinstance(row,dict) or not _identifier(row.get('_id')) or row['_id'] in ids:
                raise BackupError('Control checkpoint record rejected.')
            ids.add(row['_id'])
    for row in users:
        if set(row)-set(USER_FIELDS) or row.get('state') not in ('active','pending_deletion','purging','deleted'):
            raise BackupError('Control account fields rejected.')
        allowed={'_id','state'}
        if row['state']=='active':allowed.add('restored_at')
        if row['state'] in ('pending_deletion','purging'):
            allowed.update(USER_FIELDS)
            if (not finite(row.get('delete_after')) or not finite(row.get('delete_requested_at')) or
                    row['delete_after']<row['delete_requested_at'] or not _identifier(row.get('deletion_id')) or
                    not _identifier(row.get('subject'))):
                raise BackupError('Control recovery state rejected.')
        if set(row)-allowed:raise BackupError('Unnecessary control account fields rejected.')
        for field in ('delete_after','delete_requested_at','restored_at'):
            if field in row and not finite(row[field]):raise BackupError('Control timestamp rejected.')
    for row in markers:
        if set(row)-set(MARKER_FIELDS):raise BackupError('Control suppression fields rejected.')
        validate_marker(row)
        for field in ('completed_at',):
            if field in row and not finite(row[field]):raise BackupError('Control timestamp rejected.')
        if 'deleted_at' in row:
            try:
                stamp=datetime.fromisoformat(row['deleted_at'].replace('Z','+00:00'))
                if stamp.tzinfo is None:raise ValueError()
            except (ValueError,AttributeError,TypeError):
                raise BackupError('Control deletion timestamp rejected.') from None


def project_user(row):
    """Keep lifecycle policy; omit email, credentials and active provider IDs."""
    state=row.get('state');fields=('_id','state')
    if state=='active':fields+=('restored_at',)
    elif state in ('pending_deletion','purging'):fields=USER_FIELDS
    return {field:deepcopy(row[field]) for field in fields if field in row}


def seal_controls(users,markers,key,source_id,*,clock=None):
    stamp=time.time() if clock is None else clock
    _config(key,source_id,stamp);_validate(users,markers)
    raw=BSON.encode({'version':1,'purpose':'control-checkpoint','source_id':source_id,
                     'captured_at':stamp,'expires_at':stamp+RETENTION_SECONDS,
                     'users':users,'deletion_ledger':markers})
    if len(raw)>MAX_BYTES:raise BackupError('Control checkpoint byte bounds exceeded.')
    nonce=secrets.token_bytes(12)
    return MAGIC+nonce+AESGCM(key).encrypt(nonce,raw,MAGIC)


def open_controls(blob,key,source_id,*,clock=None):
    stamp=time.time() if clock is None else clock
    _config(key,source_id,stamp)
    if not isinstance(blob,bytes) or not len(MAGIC)+28<=len(blob)<=MAX_BYTES+len(MAGIC)+28 or not blob.startswith(MAGIC):
        raise BackupError('Control checkpoint envelope rejected.')
    try:
        start=len(MAGIC);raw=AESGCM(key).decrypt(blob[start:start+12],blob[start+12:],MAGIC)
        payload=BSON(raw).decode()
    except Exception:
        raise BackupError('Control checkpoint authentication failed.') from None
    if (set(payload)!={'version','purpose','source_id','captured_at','expires_at','users','deletion_ledger'} or
            type(payload['version']) is not int or payload['version']!=1 or
            payload['purpose']!='control-checkpoint' or payload['source_id']!=source_id or
            not finite(payload['captured_at']) or not finite(payload['expires_at']) or
            payload['captured_at']>stamp+30 or payload['expires_at']!=payload['captured_at']+RETENTION_SECONDS or
            stamp>=payload['expires_at']):
        raise BackupError('Control checkpoint identity or validity rejected.')
    _validate(payload['users'],payload['deletion_ledger'])
    return payload


def fresh_controls(blob,key,source_id,*,clock=None):
    """Never relabel old checkpoints as fresh to bypass restore_plan's gate."""
    stamp=time.time() if clock is None else clock
    payload=open_controls(blob,key,source_id,clock=stamp)
    if not 0<=stamp-payload['captured_at']<=FRESH_SECONDS:
        raise BackupError('Checkpoint is not fresh; independent latest-state authority is required.')
    return {field:deepcopy(payload[field]) for field in ('source_id','captured_at','users','deletion_ledger')}


def read_control_rows(database,session):
    """Read bounded policy rows in the caller's consistent snapshot/txn."""
    if session is None:raise BackupError('A consistent control snapshot session is required.')
    users=[];markers={};estimated=4096
    specs=(('users',{},dict.fromkeys(USER_FIELDS,1)),
           ('deletion_ledger',{},dict.fromkeys(MARKER_FIELDS,1)),
           ('decisions',{'deleted':True},dict.fromkeys(('_id','owner_id','id','deleted_at'),1)))
    for name,query,projection in specs:
        count=0
        with database[name].find(query,projection,session=session).batch_size(100).max_time_ms(20_000) as cursor:
            for row in cursor:
                count+=1;estimated+=len(BSON.encode(row))+32
                if count>MAX_ROWS or estimated>MAX_BYTES:
                    raise BackupError('Control capture bounds exceeded.')
                if name=='users':users.append(project_user(row));continue
                if name=='decisions':
                    if (not _identifier(row.get('owner_id')) or not _identifier(row.get('id')) or
                            row.get('_id')!=row['owner_id']+':'+row['id']):
                        raise BackupError('Control workspace ownership rejected.')
                    row={'_id':'workspace:'+row['_id'],'kind':'workspace','owner_id':row['owner_id'],
                         'decision_id':row['id'],'deleted_at':row['deleted_at']}
                if row['_id'] not in markers:markers[row['_id']]=row
                elif name=='deletion_ledger':raise BackupError('Duplicate suppression record rejected.')
                # Existing ledger cutoffs win over synthesized tombstones.
    _validate(users,list(markers.values()))
    return users,list(markers.values())


def capture_controls(database,key,source_id,*,clock=None):
    """One primary snapshot, including tombstones not yet copied to the ledger."""
    stamp=time.time() if clock is None else clock
    _config(key,source_id,stamp)
    try:
        db=database.with_options(read_preference=ReadPreference.PRIMARY)
        with pymongo.timeout(35),database.client.start_session(snapshot=True) as session:
            users,markers=read_control_rows(db,session)
        return seal_controls(users,markers,key,source_id,clock=stamp)
    except BackupError:
        raise
    except Exception:
        raise BackupError('Consistent control capture failed.') from None


def main():
    import argparse
    import getpass
    import json
    import sys
    from .backup_staging import SOURCE,encryption_key,read_staging
    parser=argparse.ArgumentParser(description='Read-only minimal control checkpoint capture check; no upload or offline authority.')
    parser.add_argument('--check-capture',action='store_true',required=True)
    parser.parse_args()
    if not sys.stdin.isatty():
        print('Run privately in an interactive Terminal with hidden credentials.');return 1
    print('Reads minimal lifecycle policy, deletion ledger and workspace tombstones in one snapshot.')
    print('Encrypts in memory only. No upload, saved file, source write, email, deletion or activation.')
    try:
        if input('Type CHECK CONTROL CAPTURE to continue: ')!='CHECK CONTROL CAPTURE':
            print('Cancelled; no request made.');return 1
        key=encryption_key(getpass.getpass('Saved BACKUP ENCRYPTION key (hidden): '))
        password=getpass.getpass('pdw_staging_backup DATABASE PASSWORD (hidden): ')
        blob=read_staging(password,lambda db:capture_controls(db,key,SOURCE))
        payload=open_controls(blob,key,SOURCE)
        fresh_controls(blob,key,SOURCE)
        print(json.dumps({'source_role_verified':True,'consistent_control_snapshot':True,
                          'authenticated_roundtrip':True,'encrypted_bytes':len(blob),
                          'control_users':len(payload['users']),'suppression_markers':len(payload['deletion_ledger']),
                          'uploaded':False,'durable_controls_verified':False,'offline_restore_authorized':False}))
        return 0
    except (Exception,KeyboardInterrupt):
        print('Control capture check not confirmed. No writes or uploads requested.');return 1


if __name__=='__main__':
    raise SystemExit(main())

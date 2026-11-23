"""Authenticated write-ahead control history prototype; no live mutation hooks.

Integrity of a supplied prefix is not evidence it is the latest complete log.
The reducer deliberately never emits restore_plan controls or offline authority.
"""
from copy import deepcopy
import hashlib
import re
import secrets
import time

from bson import BSON
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .backup_archive import BackupError,finite
from .backup_controls import MAX_BYTES,RETENTION_SECONDS,_config,_identifier,_validate

MAGIC=b'PDWJOURNAL1\0'
ZERO='0'*64
MAX_RECORDS=1000
MAX_HISTORY_BYTES=8*1024*1024
MAX_EPOCH_SECONDS=90*86400  # Prototype bound; off-site retention/rollover not activated.
KINDS=('baseline','prepare','commit','abort')
OPERATIONS=('create_user','request_deletion','cancel_deletion','workspace_delete','begin_purge','finish_purge')
COMMON={'version','source_id','epoch','sequence','previous_sha256','issued_at','kind','data'}


def fingerprint(blob):return hashlib.sha256(blob).hexdigest()


def _hex(value,length):return isinstance(value,str) and re.fullmatch('[0-9a-f]{'+str(length)+'}',value) is not None


def _record(record):
    if (not isinstance(record,dict) or set(record)!=COMMON or type(record['version']) is not int or
            record['version']!=1 or not _identifier(record['source_id']) or not _hex(record['epoch'],32) or
            type(record['sequence']) is not int or not 0<=record['sequence']<MAX_RECORDS or
            not _hex(record['previous_sha256'],64) or not finite(record['issued_at']) or
            record['kind'] not in KINDS or not isinstance(record['data'],dict)):
        raise BackupError('Control journal record rejected.')
    data=record['data']
    if record['kind']=='baseline':
        if (record['sequence']!=0 or record['previous_sha256']!=ZERO or
                set(data)!={'captured_at','users','deletion_ledger'} or not finite(data['captured_at']) or
                not 0<=record['issued_at']-data['captured_at']<=300):
            raise BackupError('Control journal baseline rejected.')
        _validate(data['users'],data['deletion_ledger'])
    elif record['kind']=='prepare':
        if (set(data)!={'operation_id','operation','owner_id','decision_id','before','after','markers'} or
                not _hex(data['operation_id'],32) or data['operation'] not in OPERATIONS or
                not _identifier(data['owner_id']) or
                not (data['decision_id'] is None or _identifier(data['decision_id']))):
            raise BackupError('Control journal intent rejected.')
        for field in ('before','after'):
            row=data[field]
            if field=='before' and row is None:continue
            _validate([row],[])
            if row['_id']!=data['owner_id']:raise BackupError('Control intent ownership rejected.')
        _validate([],data['markers'])
        if any(row['owner_id']!=data['owner_id'] for row in data['markers']):
            raise BackupError('Control intent marker ownership rejected.')
    elif set(data)!={'operation_id','prepare_sha256'} or not _hex(data.get('operation_id'),32) or not _hex(data.get('prepare_sha256'),64):
        raise BackupError('Control journal outcome rejected.')


def seal_record(record,key):
    _record(record);_config(key,record['source_id'],record['issued_at'])
    raw=BSON.encode(record)
    if len(raw)>MAX_BYTES:raise BackupError('Control journal record bounds exceeded.')
    nonce=secrets.token_bytes(12)
    return MAGIC+nonce+AESGCM(key).encrypt(nonce,raw,MAGIC)


def open_record(blob,key,source_id,*,clock=None):
    stamp=time.time() if clock is None else clock
    _config(key,source_id,stamp)
    if not isinstance(blob,bytes) or not len(MAGIC)+28<=len(blob)<=MAX_BYTES+len(MAGIC)+28 or not blob.startswith(MAGIC):
        raise BackupError('Control journal envelope rejected.')
    try:
        start=len(MAGIC)
        record=BSON(AESGCM(key).decrypt(blob[start:start+12],blob[start+12:],MAGIC)).decode()
    except Exception:
        raise BackupError('Control journal authentication failed.') from None
    _record(record)
    if record['source_id']!=source_id or record['issued_at']>stamp+30:
        raise BackupError('Control journal source or timestamp rejected.')
    return record


def _transition(data,users,markers,stamp):
    owner=data['owner_id'];before=data['before'];after=data['after'];op=data['operation']
    if before!=users.get(owner):raise BackupError('Control intent precondition differs from journal state.')
    if op!='workspace_delete' and data['decision_id'] is not None:
        raise BackupError('Unexpected workspace identity in account operation.')
    if 'account:'+owner in markers and op not in ('finish_purge',):
        raise BackupError('Suppressed account cannot be reactivated.')
    if op=='create_user':
        valid=before is None and after=={'_id':owner,'state':'active'} and not data['markers']
    elif op=='request_deletion':
        valid=(before is not None and before['state']=='active' and after['state']=='pending_deletion' and
               0<=stamp-after['delete_requested_at']<=300 and
               after['delete_after']==after['delete_requested_at']+RETENTION_SECONDS and
               not data['markers'])
    elif op=='cancel_deletion':
        valid=(before is not None and before['state']=='pending_deletion' and stamp<before['delete_after'] and
               set(after)=={'_id','state','restored_at'} and after['state']=='active' and
               0<=stamp-after['restored_at']<=300 and not data['markers'])
    elif op=='workspace_delete':
        expected='workspace:'+owner+':'+str(data['decision_id'])
        valid=(before is not None and before['state']=='active' and before==after and
               data['decision_id'] is not None and len(data['markers'])==1 and
               data['markers'][0]['_id']==expected and data['markers'][0]['kind']=='workspace')
    elif op=='begin_purge':
        base={'_id':'account:'+owner,'kind':'account','owner_id':owner,
              'delete_after':before.get('delete_after') if before else None,
              'requested_at':before.get('delete_requested_at') if before else None}
        removed=data['markers'][0] if len(data['markers'])==1 else {}
        removal_valid=(set(removed)==set(base)|{'active_purged_at','backup_removal_due'} and
                       all(removed.get(k)==v for k,v in base.items()) and finite(removed.get('active_purged_at')) and
                       before is not None and before['delete_after']<=removed['active_purged_at']<=stamp and
                       0<=stamp-removed['active_purged_at']<=300 and
                       removed.get('backup_removal_due')==removed['active_purged_at']+RETENTION_SECONDS)
        valid=(before is not None and before['state']=='pending_deletion' and stamp>=before['delete_after'] and
               after=={**before,'state':'purging'} and len(data['markers'])==1 and
               (data['markers'][0]==base or removal_valid))
    else:  # finish_purge: a completed deletion never becomes a cancellation.
        valid=(before is not None and before['state']=='purging' and after=={'_id':owner,'state':'deleted'} and
               len(data['markers'])==1 and data['markers'][0]['_id']=='account:'+owner and
               'account:'+owner in markers and
               all(data['markers'][0].get(k)==v for k,v in markers['account:'+owner].items()) and
               finite(data['markers'][0].get('active_purged_at')) and
               before['delete_after']<=data['markers'][0]['active_purged_at']<=stamp and
               data['markers'][0].get('backup_removal_due')==data['markers'][0]['active_purged_at']+RETENTION_SECONDS)
    if not valid:raise BackupError('Control lifecycle transition rejected.')
    for row in data['markers']:
        previous=markers.get(row['_id'],{})
        if any(row.get(k)!=v for k,v in previous.items()):
            raise BackupError('Existing suppression data cannot be removed or changed.')


def inspect_history(blobs,key,source_id,expected_root,*,clock=None):
    """Verify an explicitly pinned ordered log; report uncertainty, never authority.

    An old valid prefix still passes integrity. A future storage/freeze barrier
    must establish completeness before this state can be used for recovery.
    """
    stamp=time.time() if clock is None else clock
    if (not isinstance(blobs,(list,tuple)) or not 1<=len(blobs)<=MAX_RECORDS or
            not _hex(expected_root,64) or any(not isinstance(b,bytes) for b in blobs) or
            sum(map(len,blobs))>MAX_HISTORY_BYTES or fingerprint(blobs[0])!=expected_root):
        raise BackupError('Control journal root or history bounds rejected.')
    users={};markers={};pending=None;used=set();previous=ZERO;epoch=None;issued=None;captured=None
    for sequence,blob in enumerate(blobs):
        record=open_record(blob,key,source_id,clock=stamp)
        if (record['sequence']!=sequence or record['previous_sha256']!=previous or
                (epoch is not None and record['epoch']!=epoch) or
                (issued is not None and record['issued_at']<issued)):
            raise BackupError('Missing, forked or reordered control history.')
        if sequence==0:
            if record['kind']!='baseline':raise BackupError('Control baseline required.')
            captured=record['data']['captured_at']
            if stamp>=captured+MAX_EPOCH_SECONDS:raise BackupError('Control journal epoch expired; reviewed rollover is required.')
            users={r['_id']:deepcopy(r) for r in record['data']['users']}
            markers={r['_id']:deepcopy(r) for r in record['data']['deletion_ledger']}
        elif record['kind']=='prepare':
            data=record['data']
            if pending or data['operation_id'] in used:raise BackupError('Unresolved or repeated control intent.')
            _transition(data,users,markers,record['issued_at'])
            pending=(fingerprint(blob),deepcopy(data));used.add(data['operation_id'])
        elif record['kind'] in ('commit','abort'):
            if (not pending or record['data']!={'operation_id':pending[1]['operation_id'],'prepare_sha256':pending[0]}):
                raise BackupError('Control outcome does not match its prepared intent.')
            if record['kind']=='commit':
                data=pending[1];users[data['owner_id']]=deepcopy(data['after'])
                for marker in data['markers']:markers[marker['_id']]=deepcopy(marker)
            pending=None
        else:raise BackupError('Repeated control baseline rejected.')
        previous=fingerprint(blob);epoch=record['epoch'];issued=record['issued_at']
    return {'source_id':source_id,'epoch':epoch,'root_sha256':expected_root,'head_sha256':previous,
            'next_sequence':len(blobs),'baseline_captured_at':captured,'users':list(users.values()),
            'deletion_ledger':list(markers.values()),'unresolved_intent':pending[1] if pending else None,
            'history_integrity_verified':True,'history_completeness_verified':False,
            'offline_restore_authorized':False}


def baseline(checkpoint,key,source_id,*,clock=None):
    from .backup_controls import fresh_controls
    stamp=time.time() if clock is None else clock
    data=fresh_controls(checkpoint,key,source_id,clock=stamp)
    data.pop('source_id')
    record={'version':1,'source_id':source_id,'epoch':secrets.token_hex(16),'sequence':0,
            'previous_sha256':ZERO,'issued_at':stamp,'kind':'baseline','data':data}
    return seal_record(record,key)


def append(blobs,key,source_id,expected_root,kind,data,*,clock=None):
    """Build/validate a candidate. Caller must preserve it before local effects."""
    stamp=time.time() if clock is None else clock
    state=inspect_history(blobs,key,source_id,expected_root,clock=stamp)
    if kind not in ('prepare','commit','abort'):raise BackupError('Control append kind rejected.')
    record={'version':1,'source_id':source_id,'epoch':state['epoch'],'sequence':state['next_sequence'],
            'previous_sha256':state['head_sha256'],'issued_at':stamp,'kind':kind,'data':deepcopy(data)}
    blob=seal_record(record,key)
    inspect_history([*blobs,blob],key,source_id,expected_root,clock=stamp)
    return blob

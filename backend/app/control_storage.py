"""Separate append-only B2 control namespace; no live credentials or activation.

Keys are exact bucket/prefix scoped and cannot delete or modify lifecycle rules.
Complete version enumeration and authenticated history are inspection evidence;
they are not a recovery freeze barrier or an automatic latest-state grant.
"""
import hashlib
import math
import re
import time
from urllib.parse import quote,urlsplit

import httpx

from .backup_archive import BackupError
from .backup_storage import AUTHORIZE,BUCKET_ID,BUCKET_NAME,BackupStorageError,_endpoint,_json,_token
from .control_journal import MAX_HISTORY_BYTES,MAX_RECORDS,MAX_BYTES,MAGIC,fingerprint,inspect_history,open_record

PREFIX='controls/'
CAPABILITIES={'writer':{'listBuckets','writeFiles'},'reader':{'listBuckets','listFiles','readFiles'}}
INSPECTION_SECONDS=90


def check_keys(writer_id,writer_key,reader_id,reader_key,*,client_factory=httpx.Client):
    """Read-only authorization/scope and expiration metadata; never uploads."""
    if writer_id==reader_id or writer_key==reader_key:raise BackupStorageError('Separate control keys required.')
    try:
        result={}
        with client_factory(timeout=httpx.Timeout(10,connect=5),follow_redirects=False,trust_env=False) as client:
            for kind,key_id,secret in (('writer',writer_id,writer_key),('reader',reader_id,reader_key)):
                auth,_=authorize(client,key_id,secret,kind);expires=auth.get('applicationKeyExpirationTimestamp')
                result[kind+'_key_expires_at']=expires/1000 if type(expires) in (int,float) and math.isfinite(expires) and expires>0 else None
        return result
    except BackupStorageError:raise
    except Exception:raise BackupStorageError('Control key health could not be confirmed.') from None


def _hex(value,length):return isinstance(value,str) and re.fullmatch('[0-9a-f]{'+str(length)+'}',value) is not None


def authorize(client,key_id,application_key,kind):
    if kind not in CAPABILITIES:raise BackupStorageError('Control key purpose rejected.')
    _token(key_id);_token(application_key)
    auth=_json(client,'GET',AUTHORIZE,auth=httpx.BasicAuth(key_id,application_key))
    try:
        storage=auth['apiInfo']['storageApi'];allowed=storage['allowed']
        if (allowed.get('buckets')!=[{'id':BUCKET_ID,'name':BUCKET_NAME}] or
                allowed.get('namePrefix')!=PREFIX or not isinstance(allowed.get('capabilities'),list) or
                set(allowed['capabilities'])!=CAPABILITIES[kind]):
            raise ValueError()
        _endpoint(storage['apiUrl']);_token(auth['authorizationToken'])
        return auth,storage
    except Exception:
        raise BackupStorageError('Dedicated control key scope rejected.') from None


def upload_record(blob,key,source_id,key_id,application_key,*,client_factory=httpx.Client,clock=None):
    """One immutable content-addressed object, no retries and no source writes."""
    try:record=open_record(blob,key,source_id,clock=clock)
    except BackupError:raise BackupStorageError('Control record rejected before upload.') from None
    name=PREFIX+record['epoch']+'/'+fingerprint(blob)+'.pdwcontrol'
    checksum=hashlib.sha1(blob).hexdigest()
    try:
        with client_factory(timeout=httpx.Timeout(30,connect=10),follow_redirects=False,trust_env=False) as client:
            auth,storage=authorize(client,key_id,application_key,'writer')
            upload=_json(client,'POST',_endpoint(storage['apiUrl'])+'/b2api/v4/b2_get_upload_url',
                         headers={'Authorization':auth['authorizationToken']},json={'bucketId':BUCKET_ID})
            if upload.get('bucketId')!=BUCKET_ID:raise BackupStorageError('Control upload bucket rejected.')
            result=_json(client,'POST',_endpoint(upload['uploadUrl'],upload=True),
                         headers={'Authorization':_token(upload['authorizationToken']),'X-Bz-File-Name':name,
                                  'Content-Type':'application/octet-stream','X-Bz-Content-Sha1':checksum,
                                  'X-Bz-Server-Side-Encryption':'AES256'},content=blob)
            if (result.get('bucketId')!=BUCKET_ID or result.get('fileName')!=name or
                    type(result.get('contentLength')) is not int or result['contentLength']!=len(blob) or
                    result.get('contentSha1')!=checksum or not isinstance(result.get('fileId'),str) or not result['fileId']):
                raise BackupStorageError('Control upload acknowledgement rejected.')
            return {'file_name':name,'sha256':fingerprint(blob),'bytes':len(blob),'upload_acknowledged':True,
                    'key_expires_at':auth.get('applicationKeyExpirationTimestamp'),
                    'durable_controls_verified':False,'offline_restore_authorized':False}
    except BackupStorageError:raise
    except Exception:raise BackupStorageError('Control upload not confirmed; inspect storage before retrying.') from None


def _download(client,storage,token,file_id,*,deadline=None,monotonic=time.monotonic):
    base=storage.get('downloadUrl');parsed=urlsplit(base or '')
    if (parsed.scheme!='https' or not re.fullmatch(r'f[0-9]+\.backblazeb2\.com',parsed.netloc) or
            parsed.path not in ('','/') or parsed.query or parsed.fragment):
        raise BackupStorageError('Control download endpoint rejected.')
    _token(file_id)
    if deadline is not None and monotonic()>=deadline:raise BackupStorageError('Control download deadline exceeded.')
    url=base.rstrip('/')+'/b2api/v4/b2_download_file_by_id?fileId='+quote(file_id,safe='')
    with client.stream('GET',url,headers={'Authorization':token}) as response:
        if response.status_code!=200:raise BackupStorageError('Control download failed.')
        size=0;chunks=[]
        for part in response.iter_bytes():
            if deadline is not None and monotonic()>=deadline:raise BackupStorageError('Control download deadline exceeded.')
            size+=len(part)
            if size>MAX_BYTES+len(MAGIC)+28:raise BackupStorageError('Control download bounds exceeded.')
            chunks.append(part)
        return b''.join(chunks)


def read_history(epoch,expected_root,key,source_id,key_id,application_key,*,client_factory=httpx.Client,clock=None,monotonic=time.monotonic,max_versions=MAX_RECORDS,inspection_seconds=INSPECTION_SECONDS):
    """Enumerate every version in one explicit epoch; no automatic latest epoch."""
    if (not _hex(epoch,32) or not _hex(expected_root,64) or type(max_versions) is not int or
            not 1<=max_versions<=MAX_RECORDS or type(inspection_seconds) not in (int,float) or
            not 1<=inspection_seconds<=INSPECTION_SECONDS):raise BackupStorageError('Explicit bounded control epoch/root required.')
    prefix=PREFIX+epoch+'/';pattern=re.compile(re.escape(prefix)+r'([0-9a-f]{64})\.pdwcontrol')
    deadline=monotonic()+inspection_seconds
    def budget(client):
        remaining=deadline-monotonic()
        if remaining<=0:raise BackupStorageError('Control history inspection deadline exceeded.')
        client.timeout=httpx.Timeout(min(30,remaining),connect=min(10,remaining))
    try:
        with client_factory(timeout=httpx.Timeout(30,connect=10),follow_redirects=False,trust_env=False) as client:
            budget(client)
            auth,storage=authorize(client,key_id,application_key,'reader');token=auth['authorizationToken']
            body={'bucketId':BUCKET_ID,'prefix':prefix,'maxFileCount':100}
            versions=[];seen_pages=set()
            while True:
                budget(client)
                result=_json(client,'POST',_endpoint(storage['apiUrl'])+'/b2api/v4/b2_list_file_versions',
                             headers={'Authorization':token},json=body)
                files=result.get('files')
                if not isinstance(files,list) or len(files)>100:raise BackupStorageError('Control version listing rejected.')
                for row in files:
                    if (not isinstance(row,dict) or not isinstance(row.get('fileName'),str) or
                            not pattern.fullmatch(row['fileName']) or row.get('action')!='upload' or
                            not isinstance(row.get('fileId'),str) or not row['fileId'] or
                            type(row.get('contentLength')) is not int or
                            not len(MAGIC)+28<=row['contentLength']<=MAX_BYTES+len(MAGIC)+28):
                        raise BackupStorageError('Hidden, removed or malformed control version rejected.')
                    versions.append(row)
                    if len(versions)>max_versions:raise BackupStorageError('Control version count bounds exceeded.')
                next_name=result.get('nextFileName');next_id=result.get('nextFileId')
                if next_name is None and next_id is None:break
                if (not isinstance(next_name,str) or not next_name.startswith(prefix) or
                        not isinstance(next_id,str) or not next_id or not files or
                        (next_name,next_id) in seen_pages):
                    raise BackupStorageError('Incomplete control version listing rejected.')
                seen_pages.add((next_name,next_id));body={**body,'startFileName':next_name,'startFileId':next_id}
            if not versions:raise BackupStorageError('Control epoch has no verified baseline.')
            records={};total=0;seen_ids=set()
            for row in versions:
                budget(client)
                if row['fileId'] in seen_ids:raise BackupStorageError('Duplicate control file ID rejected.')
                seen_ids.add(row['fileId'])
                # Bound aggregate transfers even for many individually valid objects.
                total+=row['contentLength']
                if total>MAX_HISTORY_BYTES:raise BackupStorageError('Control history byte bounds exceeded.')
                blob=_download(client,storage,token,row['fileId'],deadline=deadline,monotonic=monotonic)
                digest=pattern.fullmatch(row['fileName']).group(1)
                if len(blob)!=row['contentLength'] or fingerprint(blob)!=digest:
                    raise BackupStorageError('Control object fingerprint mismatch.')
                record=open_record(blob,key,source_id,clock=clock)
                if record['epoch']!=epoch:raise BackupStorageError('Control object epoch mismatch.')
                # Byte-identical retry versions are idempotent, not extra events.
                existing=records.get(record['sequence'])
                if existing is not None and existing!=blob:raise BackupStorageError('Forked control sequence rejected.')
                records[record['sequence']]=blob
            ordered=[records[n] for n in sorted(records)]
            state=inspect_history(ordered,key,source_id,expected_root,clock=clock)
            return {'state':state,'records':ordered,'listed_versions':len(versions),
                    'provider_listing_completed':True,'offline_restore_authorized':False}
    except BackupStorageError:raise
    except Exception:raise BackupStorageError('Independent control history inspection failed.') from None


def main():
    """One fictional upload/read exercise; owner privately supplies scoped keys."""
    import argparse
    import getpass
    import json
    import secrets
    import sys
    from .backup_controls import seal_controls
    from .control_journal import baseline
    parser=argparse.ArgumentParser(description='Fictional encrypted control transport check; no Atlas/app access.')
    parser.add_argument('--exercise-fixture',action='store_true',required=True)
    parser.parse_args()
    if not sys.stdin.isatty():
        print('Run privately in an interactive Terminal with hidden control-key credentials.');return 1
    print('Uploads one small FICTIONAL control record to the existing private B2 bucket under controls/.')
    print('Reads that exact journal back with the separate control reader key. No Atlas, email or live app access.')
    print('The temporary fixture encryption key is discarded. No real control preservation is enabled.')
    print('No lifecycle rule is installed by this command. The fictional encrypted object remains until separately expired/deleted.')
    phase='confirmation'
    try:
        if input('Type UPLOAD CONTROL FIXTURE to authorize one upload: ')!='UPLOAD CONTROL FIXTURE':
            print('Cancelled; no request made.');return 1
        writer_id=getpass.getpass('B2 CONTROL WRITER keyID (hidden): ')
        writer_key=getpass.getpass('B2 CONTROL WRITER applicationKey (hidden): ')
        reader_id=getpass.getpass('B2 CONTROL READER keyID (hidden): ')
        reader_key=getpass.getpass('B2 CONTROL READER applicationKey (hidden): ')
        key=secrets.token_bytes(32);source='fictional-control-transport';stamp=time.time()
        checkpoint=seal_controls([{'_id':'fictional-owner','state':'active'}],[],key,source,clock=stamp)
        blob=baseline(checkpoint,key,source,clock=stamp)
        phase='upload';receipt=upload_record(blob,key,source,writer_id,writer_key)
        print(json.dumps({'file_name':receipt['file_name'],'sha256':receipt['sha256'],
                          'bytes':receipt['bytes'],'upload_acknowledged':True}))
        phase='download'
        epoch=open_record(blob,key,source)['epoch']
        result=read_history(epoch,fingerprint(blob),key,source,reader_id,reader_key)
        if result['records']!=[blob]:raise BackupStorageError('Fictional control roundtrip mismatch.')
        print(json.dumps({'fixture_roundtrip_verified':True,'provider_listing_completed':True,
                          'history_integrity_verified':True,'real_controls_uploaded':False,
                          'durable_controls_verified':False,'offline_restore_authorized':False}))
        return 0
    except (Exception,KeyboardInterrupt):
        print('Control fixture exercise not confirmed at '+phase+'. Inspect B2 before repeating an uncertain upload.')
        return 1


if __name__=='__main__':raise SystemExit(main())

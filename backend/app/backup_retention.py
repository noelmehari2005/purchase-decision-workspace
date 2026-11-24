"""Read-only expiration evidence for one known disposable fictional probe."""
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import time

import httpx

from .backup_recovery import authorize_reader
from .backup_storage import BUCKET_ID, BUCKET_NAME, BackupStorageError, _endpoint, _json, _token

# Original 311-byte fictional transport probe; never the real staging archive.
PROBE='archives/3b4fe0d6dbc647c189690f3cb6c60327.pdwbackup'


def _files(result):
    files=result.get('files')
    if (not isinstance(files,list) or len(files)>100 or result.get('nextFileName') is not None or
            result.get('nextFileId') is not None or
            any(not isinstance(row,dict) or row.get('fileName')!=PROBE or
                row.get('action') not in ('upload','hide') for row in files)):
        raise BackupStorageError('Complete probe version listing was not confirmed.')
    return files


def _summary(files):
    return {'probe':PROBE,'probe_versions_present':len(files),
            'uploaded_versions_present':sum(row['action']=='upload' for row in files),
            'hide_markers_present':sum(row['action']=='hide' for row in files),
            'probe_expiry_verified':not files,'real_archive_expiry_verified':False,
            'deletion_requested_by_command':False}


def check_probe(key_id,application_key,*,client_factory=httpx.Client):
    try:
        with client_factory(timeout=httpx.Timeout(30,connect=10),follow_redirects=False,trust_env=False) as client:
            auth,storage=authorize_reader(client,key_id,application_key)
            result=_json(client,'POST',_endpoint(storage['apiUrl'])+'/b2api/v4/b2_list_file_versions',
                         headers={'Authorization':auth['authorizationToken']},
                         json={'bucketId':BUCKET_ID,'prefix':PROBE,'maxFileCount':100})
            return _summary(_files(result))
    except BackupStorageError:
        raise
    except Exception:
        raise BackupStorageError('Probe retention check failed.') from None


def _visible_setting(value):
    if not isinstance(value,dict) or value.get('isClientAuthorizedToRead') is not True:
        return 'not_visible_to_reader'
    return value.get('value')


def diagnose_probe(key_id,application_key,*,client_factory=httpx.Client,clock=time.time):
    """Three read-only calls: scoped authorization, exact bucket, probe versions.

    Only matching lifecycle fields and known probe metadata leave this helper.
    Missing retention permissions remain unknown, never interpreted as off.
    """
    server_dates=[]
    def date_header(response):
        try:
            parsed=parsedate_to_datetime(response.headers.get('Date',''))
            if parsed.tzinfo is not None:server_dates.append(parsed.timestamp())
        except (ValueError,TypeError,OverflowError):pass
    try:
        with client_factory(timeout=httpx.Timeout(30,connect=10),follow_redirects=False,trust_env=False,
                            event_hooks={'response':[date_header]}) as client:
            auth,storage=authorize_reader(client,key_id,application_key)
            base=_endpoint(storage['apiUrl']);token=_token(auth['authorizationToken'])
            data=_json(client,'POST',base+'/b2api/v4/b2_list_buckets',
                       headers={'Authorization':token},json={'accountId':_token(auth['accountId']),'bucketId':BUCKET_ID})
            buckets=data.get('buckets')
            if (not isinstance(buckets,list) or len(buckets)!=1 or not isinstance(buckets[0],dict) or
                    buckets[0].get('bucketId')!=BUCKET_ID or buckets[0].get('bucketName')!=BUCKET_NAME):
                raise BackupStorageError('Exact probe bucket was not confirmed.')
            bucket=buckets[0];rules=bucket.get('lifecycleRules')
            if not isinstance(rules,list) or len(rules)>100:
                raise BackupStorageError('Lifecycle rule response rejected.')
            matching=[]
            for rule in rules:
                if not isinstance(rule,dict) or not isinstance(rule.get('fileNamePrefix'),str):
                    raise BackupStorageError('Lifecycle prefix response rejected.')
                if not PROBE.startswith(rule['fileNamePrefix']):continue
                safe={'fileNamePrefix':rule['fileNamePrefix']}
                for field in ('daysFromUploadingToHiding','daysFromHidingToDeleting'):
                    value=rule.get(field)
                    if value is not None and (type(value) is not int or value<1):
                        raise BackupStorageError('Lifecycle age response rejected.')
                    safe[field]=value
                matching.append(safe)
            hiding=[r['daysFromUploadingToHiding'] for r in matching if r['daysFromUploadingToHiding'] is not None]
            deleting=[r['daysFromHidingToDeleting'] for r in matching if r['daysFromHidingToDeleting'] is not None]
            hide=min(hiding) if hiding else None;delete=min(deleting) if deleting else None
            # Only the version-list response Date is used to judge current age.
            server_dates.clear()
            files=_files(_json(client,'POST',base+'/b2api/v4/b2_list_file_versions',
                headers={'Authorization':token},json={'bucketId':BUCKET_ID,'prefix':PROBE,'maxFileCount':100}))
            server=server_dates[-1] if server_dates else None
            iso=lambda stamp:datetime.fromtimestamp(stamp,timezone.utc).isoformat().replace('+00:00','Z')
            versions=[]
            for row in files:
                value=row.get('uploadTimestamp')
                if isinstance(value,str) and value.isascii() and value.isdigit() and len(value)<=16:value=int(value)
                if type(value) is not int or value<=0:raise BackupStorageError('Probe upload timestamp rejected.')
                stamp=value/1000
                item={'action':row['action'],'uploaded_at_utc':iso(stamp),
                      'age_hours_at_provider':round((server-stamp)/3600,2) if server is not None else None}
                if row['action']=='upload':
                    # Never emit arbitrary provider metadata, IDs or body fields.
                    retention=_visible_setting(row.get('fileRetention'))
                    mode=retention.get('mode') if isinstance(retention,dict) else 'not_visible_to_reader'
                    item['file_retention_mode']=mode if mode in (None,'governance','compliance') else 'not_visible_to_reader'
                    hold=_visible_setting(row.get('legalHold'))
                    item['legal_hold']=hold if hold in (None,'on','off') else 'not_visible_to_reader'
                versions.append(item)
            observation='timing_unverified'
            if not files:observation='probe_absent'
            elif hide is None:observation='no_upload_to_hide_rule'
            elif len(files)==1 and files[0]['action']=='upload' and server is not None:
                age=versions[0]['age_hours_at_provider']
                observation=('future_upload_timestamp' if age<0 else
                    'hiding_not_observed_after_daily_window' if age>=24*(hide+1) else 'awaiting_daily_processing')
            elif any(row['action']=='hide' for row in files):observation='hidden_versions_still_present'
            lock=_visible_setting(bucket.get('fileLockConfiguration'))
            enabled=lock.get('isFileLockEnabled') if isinstance(lock,dict) else None
            return {**_summary(files),'bucket_confirmed':True,'matching_lifecycle_rules':matching,
                    'effective_hide_days':hide,'effective_delete_days':delete,
                    'bucket_object_lock_enabled':enabled if type(enabled) is bool else 'not_visible_to_reader',
                    'provider_time_utc':iso(server) if server is not None else None,
                    'local_minus_provider_seconds':round(clock()-server,1) if server is not None else None,
                    'probe_versions':versions,'observation':observation,
                    'processing_sla_verified':False,'rules_changed':False}
    except BackupStorageError:raise
    except Exception:raise BackupStorageError('Probe lifecycle diagnosis not confirmed.') from None


def main():
    import argparse
    import getpass
    import json
    import sys
    parser=argparse.ArgumentParser(description='Read-only B2 version check for the known disposable expiry probe.')
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check-probe',action='store_true')
    mode.add_argument('--diagnose-probe',action='store_true')
    args=parser.parse_args()
    if not sys.stdin.isatty():
        print('Run interactively with hidden reader credentials.');return 1
    try:
        key_id=getpass.getpass('B2 READER keyID (hidden): ')
        app_key=getpass.getpass('B2 READER applicationKey (hidden): ')
        print(json.dumps((diagnose_probe if args.diagnose_probe else check_probe)(key_id,app_key)))
        return 0
    except (Exception,KeyboardInterrupt):
        print('Probe retention check not confirmed. No files were changed or deleted.');return 1


if __name__=='__main__':
    raise SystemExit(main())

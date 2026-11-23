"""Default-off automatic rotation job for the existing signed maintenance path."""
import math
import hashlib
import os
import time

from .backup_staging import DATABASE,SOURCE,encryption_key
from .backup_storage import _token
from .control_auto import AutomaticRotation,MAX_UPLOAD_ATTEMPTS
from .control_budget import ControlBudget
from .control_change import ControlChangeError
from .control_fence import ANCHOR,MongoControlFence
from .control_journal import MAX_RECORDS
from .control_registry import assert_registered
from .maintenance_lease import MaintenanceLease

_last_key_context=None  # Process memory only; force validation after every restart/config change.


def bounded_history(database,budget,epoch,root,key,reader_id,reader_key):
    from .control_storage import read_history
    anchor=database.control_journal_state.find_one({'_id':ANCHOR},{'_id':0})
    if not isinstance(anchor,dict):raise ControlChangeError('Control inspection anchor missing.')
    if anchor.get('epoch')==epoch and anchor.get('root_sha256')==root:
        count=anchor.get('next_sequence')
        if type(count) is not int or not 1<=count<=MAX_RECORDS:raise ControlChangeError('Control inspection count rejected.')
        bound=min(MAX_RECORDS,count+MAX_UPLOAD_ATTEMPTS+1)
    else:
        pointer=anchor.get('auto_rotation',{}).get('pointer',{})
        if pointer.get('epoch')!=epoch or pointer.get('root_sha256')!=root:
            raise ControlChangeError('Control inspection epoch differs.')
        bound=MAX_UPLOAD_ATTEMPTS
    budget.inspection(bound)
    return read_history(epoch,root,key,SOURCE,reader_id,reader_key,max_versions=bound,inspection_seconds=20)


def run(database,*,environ=None,clock=time.time,registry_factory=assert_registered,rotation_factory=AutomaticRotation,key_check=None):
    global _last_key_context
    env=os.environ if environ is None else environ
    enabled=env.get('PDW_CONTROL_AUTOMATION_ENABLED','0')
    if enabled=='0':return {'status':'disabled'}  # No database/provider side effects.
    if (enabled!='1' or env.get('PDW_CONTROL_JOURNAL_ENABLED')!='1' or
            env.get('PDW_CONTROL_ROTATION_MODE')!='automatic' or env.get('PDW_RUNTIME')!='staging' or database.name!=DATABASE):
        raise ControlChangeError('Automatic staging control job is not configured.')
    anchor=database.control_journal_state.find_one({'_id':ANCHOR},{'_id':0})
    registry=registry_factory(anchor,env,check_remote=False)
    key=encryption_key(env.get('PDW_CONTROL_ENCRYPTION_KEY'))
    wid=_token(env.get('PDW_CONTROL_WRITER_KEY_ID'));wkey=_token(env.get('PDW_CONTROL_WRITER_APPLICATION_KEY'))
    rid=_token(env.get('PDW_CONTROL_READER_KEY_ID'));rkey=_token(env.get('PDW_CONTROL_READER_APPLICATION_KEY'))
    if wid==rid or wkey==rkey:raise ControlChangeError('Separate automatic control credentials required.')
    try:
        from .control_storage import check_keys,upload_record
        status=database.system_status.find_one({'_id':'control_automatic'}) or {}
        checked=status.get('keys_checked_at');stamp=clock()
        context=hashlib.sha256(('\0'.join((wid,wkey,rid,rkey))).encode()).digest()
        recent=(context==_last_key_context and type(checked) in (int,float) and
                math.isfinite(checked) and 0<=stamp-checked<86400)
        if not recent:
            metadata=(key_check or check_keys)(wid,wkey,rid,rkey)
            database.system_status.update_one({'_id':'control_automatic'},{'$set':{**metadata,'keys_checked_at':stamp}},upsert=True)
            status.update(metadata)
            _last_key_context=context
        expires=[status.get(kind+'_key_expires_at') for kind in ('writer','reader')]
        key_due=any(type(value) not in (int,float) or not math.isfinite(value) or value<stamp+14*86400 for value in expires)
        lease=MaintenanceLease(database,name='control_journal');budget=ControlBudget(database,clock=clock)
        rotate=rotation_factory(key=key,source_id=SOURCE,epoch=anchor['epoch'],root_sha256=anchor['root_sha256'],
            lease=lease,fence=MongoControlFence(database,lease),clock=clock,registry=registry,
            upload=lambda blob:upload_record(blob,key,SOURCE,wid,wkey),
            read_history=lambda epoch,root:bounded_history(database,budget,epoch,root,key,rid,rkey))
        result=rotate.run_automatic()
        budget_due=budget.attention_required()
        result={**result,'status':'attention' if key_due or budget_due else result['status'],
                'keys_rotation_due':key_due,'budget_attention':budget_due}
        fields={'status':result['status'],'heartbeat_at':clock(),'keys_rotation_due':key_due,'budget_attention':budget_due}
        if result.get('rotated'):fields['last_rotated_at']=clock()
        database.system_status.update_one({'_id':'control_automatic'},{'$set':fields},upsert=True)
        return result
    except Exception:
        try:database.system_status.update_one({'_id':'control_automatic'},{'$set':{'status':'failed','heartbeat_at':clock()}},upsert=True)
        except Exception:pass
        raise ControlChangeError('Automatic control maintenance needs operator attention.') from None

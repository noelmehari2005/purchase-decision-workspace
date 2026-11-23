"""Read-only rotation/retention assessment. Never changes a provider rule.

The proposed B2 rule is not active or a guarantee of physical deletion. This
module cannot authorize discarding a current epoch or discovering a new one.
"""
import math
import time

from .backup_archive import BackupError
from . import control_journal as journal

ROTATION_WARNING_SECONDS=6*86400
ROTATION_WARNING_RECORDS=401
ROTATION_WARNING_BYTES=6*1024*1024
PROPOSED_RULE={'fileNamePrefix':'controls/','daysFromUploadingToHiding':27,'daysFromHidingToDeleting':1}


def assess_rotation(records,key,source_id,root_sha256,*,listed_versions=None,clock=None):
    stamp=time.time() if clock is None else clock
    state=journal.inspect_history(records,key,source_id,root_sha256,clock=stamp)
    versions=len(records) if listed_versions is None else listed_versions
    if type(versions) is not int or not len(records)<=versions<=journal.MAX_RECORDS:
        raise BackupError('Observed version count rejected.')
    age=stamp-state['baseline_captured_at'];size=sum(map(len,records))
    reasons=[]
    if age>=ROTATION_WARNING_SECONDS:reasons.append('baseline_age')
    if len(records)>=ROTATION_WARNING_RECORDS:reasons.append('record_capacity')
    if size>=ROTATION_WARNING_BYTES:reasons.append('byte_capacity')
    if state['unresolved_intent'] is not None:reasons.append('unresolved_intent')
    return {'epoch':state['epoch'],'root_sha256':root_sha256,'baseline_age_seconds':age,
            'journal_records':len(records),'listed_versions':versions,'journal_bytes':size,
            'rotation_attention_required':bool(reasons),'attention_reasons':reasons,
            'reconciliation_required':state['unresolved_intent'] is not None,
            # One authorization, paginated list requests and one download per
            # version. Retries/errors/additional guard inspections cost more.
            'inspection_http_requests_minimum':1+math.ceil(versions/100)+versions,
            'scheduled_rotation_enabled':False,'physical_expiry_verified':False,
            'deletion_requested':False,'offline_restore_authorized':False}


def validate_proposed_lifecycle(rules):
    """Reject an overlapping rule that changes the reviewed 27+1 proposal.

    This validates configuration only, not actual expiry or safe activation.
    Narrower prefixes are rejected for separate review, including fictional
    probes: they must not silently shorten a real epoch's retention window.
    """
    if not isinstance(rules,list) or len(rules)>100:raise BackupError('Lifecycle rule list rejected.')
    exact=False;hiding=[];deleting=[]
    for rule in rules:
        if not isinstance(rule,dict) or not isinstance(rule.get('fileNamePrefix'),str):
            raise BackupError('Lifecycle rule rejected.')
        prefix=rule['fileNamePrefix']
        if not ('controls/'.startswith(prefix) or prefix.startswith('controls/')):continue
        if prefix.startswith('controls/') and prefix!='controls/':
            raise BackupError('Narrower control lifecycle rule requires separate review.')
        if prefix=='controls/' and all(rule.get(k)==v for k,v in PROPOSED_RULE.items()):exact=True
        for field,values in (('daysFromUploadingToHiding',hiding),('daysFromHidingToDeleting',deleting)):
            value=rule.get(field)
            if value is not None:
                if type(value) is not int or not 1<=value<=3650:raise BackupError('Lifecycle age rejected.')
                values.append(value)
    if not exact or not hiding or not deleting or min(hiding)!=27 or min(deleting)!=1:
        raise BackupError('Effective control lifecycle differs from the reviewed proposal.')
    return {'configuration_matches_proposal':True,'physical_expiry_verified':False,
            'activation_authorized':False,'deletion_requested':False}

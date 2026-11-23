"""Primary-independent recovery planning for disposable quarantine ONLY.

Authenticated records and a matching saved head do not establish that no later
control exists. This module never marks a history complete or enables live use.
It has no database/network adapter and never relabels a baseline as fresh.
"""
from copy import deepcopy
import re
import time

from .backup_archive import BackupError,open_archive,_suppression_plan
from . import control_journal as journal


def quarantine_plan(archive_blob,archive_key,records,control_key,source_id,root_sha256,head_sha256,*,clock=None):
    stamp=time.time() if clock is None else clock
    if not isinstance(head_sha256,str) or re.fullmatch('[0-9a-f]{64}',head_sha256) is None:
        raise BackupError('An explicit independently saved control head is required.')
    payload=open_archive(archive_blob,archive_key,clock=stamp)
    if payload['source_id']!=source_id:raise BackupError('Archive and control source differ.')
    state=journal.inspect_history(records,control_key,source_id,root_sha256,clock=stamp)
    if state['head_sha256']!=head_sha256:raise BackupError('Control history does not match the saved head.')
    users={row['_id']:deepcopy(row) for row in state['users']}
    markers={row['_id']:deepcopy(row) for row in state['deletion_ledger']}
    pending=state['unresolved_intent']
    if pending is not None:
        owner=pending['owner_id'];op=pending['operation']
        if op in ('request_deletion','begin_purge'):
            users[owner]=deepcopy(pending['after'])
        elif op=='create_user':
            # An unresolved registration never grants an archived identity.
            users[owner]={'_id':owner,'state':'deleted'}
        # An unresolved cancellation retains the old pending state. An
        # unresolved finish retains purging/provider retry, not success.
        if op in ('workspace_delete','begin_purge'):
            for marker in pending['markers']:
                markers[marker['_id']]=deepcopy(marker)
    current={'users':list(users.values()),'deletion_ledger':list(markers.values()),'decisions':[],'snapshots':[]}
    plan=_suppression_plan(payload,current,stamp)
    return {'plan':plan,'source_id':source_id,'epoch':state['epoch'],'root_sha256':root_sha256,
            'head_sha256':state['head_sha256'],'baseline_captured_at':state['baseline_captured_at'],
            'journal_integrity_verified':True,'pinned_head_matched':True,
            'unresolved_intent_restricted':pending is not None,
            'history_completeness_verified':False,'offline_restore_authorized':False,
            'primary_database_used':False,'live_access_enabled':False}

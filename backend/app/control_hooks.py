"""Default-off lifecycle integration. Bootstrap/retention rollout still gated.

Once an anchor exists, removing the feature flag does not silently permit
untracked control mutations. Reads/profile refreshes and ordinary edits remain
separate from lifecycle decisions.
"""
from copy import deepcopy
from datetime import datetime,timezone
import os
import re
import secrets
import time

from pymongo import ReturnDocument

from .backup_archive import BackupError
from .backup_controls import MARKER_FIELDS,project_user
from .backup_staging import DATABASE,SOURCE,encryption_key
from .backup_storage import _token
from .control_change import ControlChange,ControlChangeError,MutationResult
from .control_fence import ANCHOR,MongoControlFence
from .maintenance_lease import MaintenanceLease
from .workspaces import StorageError

RECOVERY_SECONDS=30*86400


def unavailable():
    return StorageError(503,'control_journal_unavailable',
                        'Account changes are temporarily unavailable while deletion safeguards are checked. Try again later.')


def assert_session_policy(database,owner,environ=None):
    """Block the affected owner's private access during an uncertain change."""
    env=os.environ if environ is None else environ
    try:
        flag=env.get('PDW_CONTROL_JOURNAL_ENABLED','0')
        if flag not in ('0','1'):raise ValueError()
        anchor=database.control_journal_state.find_one({'_id':ANCHOR},{'_id':0})
        if flag=='0' and anchor is None:return
        if flag!='1' or not isinstance(anchor,dict):raise ValueError()
        mode=env.get('PDW_CONTROL_ROTATION_MODE','manual')
        if mode=='automatic':
            from .control_registry import assert_registered
            if env.get('PDW_CONTROL_AUTOMATION_ENABLED')!='1':raise ValueError()
            assert_registered(anchor,env,allow_rotating=True)
        elif (mode!='manual' or 'registry_pointer' in anchor or anchor.get('epoch')!=env.get('PDW_CONTROL_EPOCH') or
              anchor.get('root_sha256')!=env.get('PDW_CONTROL_ROOT_SHA256')):
            raise ValueError()
        if anchor.get('phase')=='ready':return
        if mode=='automatic' and anchor.get('phase')=='auto_rotating':
            # Only the epoch metadata is changing. All lifecycle writers are
            # fenced; existing private reads/ordinary saves keep their policy.
            # Account changes/registration/deletion still require _ready().
            return
        if (anchor.get('phase') in ('prepared','applying','applied','effect_absent') and
                isinstance(anchor.get('owner_id'),str) and anchor['owner_id']!=owner):return
        raise ValueError()
    except Exception:raise unavailable() from None


def configured_controls(database,environ=None):
    env=os.environ if environ is None else environ
    try:
        flag=env.get('PDW_CONTROL_JOURNAL_ENABLED','0')
        if flag not in ('0','1'):raise ValueError()
        anchor=database.control_journal_state.find_one({'_id':ANCHOR},{'_id':0})
        if anchor is not None and not isinstance(anchor,dict):raise ValueError()
        if flag=='0':
            if anchor is not None:raise ValueError()  # No flag-removal bypass.
            return None
        if env.get('PDW_RUNTIME')!='staging' or database.name!=DATABASE or not anchor:raise ValueError()
        key=encryption_key(env.get('PDW_CONTROL_ENCRYPTION_KEY'))
        epoch=env.get('PDW_CONTROL_EPOCH','');root=env.get('PDW_CONTROL_ROOT_SHA256','')
        if not re.fullmatch('[0-9a-f]{32}',epoch) or not re.fullmatch('[0-9a-f]{64}',root):raise ValueError()
        mode=env.get('PDW_CONTROL_ROTATION_MODE','manual')
        if mode=='automatic':
            from .control_registry import assert_registered
            if env.get('PDW_CONTROL_AUTOMATION_ENABLED')!='1':raise ValueError()
            assert_registered(anchor,env,allow_rotating=True)
            epoch=anchor['epoch'];root=anchor['root_sha256']
        elif mode!='manual' or 'registry_pointer' in anchor or anchor.get('epoch')!=epoch or anchor.get('root_sha256')!=root:raise ValueError()
        writer_id=_token(env.get('PDW_CONTROL_WRITER_KEY_ID'));writer_key=_token(env.get('PDW_CONTROL_WRITER_APPLICATION_KEY'))
        reader_id=_token(env.get('PDW_CONTROL_READER_KEY_ID'));reader_key=_token(env.get('PDW_CONTROL_READER_APPLICATION_KEY'))
        if writer_id==reader_id or writer_key==reader_key:raise ValueError()
        def coordinator():
            from .control_storage import read_history,upload_record
            lease=MaintenanceLease(database,name='control_journal')
            history=lambda:read_history(epoch,root,key,SOURCE,reader_id,reader_key)
            admit=None
            if mode=='automatic':
                from .control_budget import ControlBudget
                from .control_automatic_job import bounded_history
                budget=ControlBudget(database);admit=budget.change
                history=lambda:bounded_history(database,budget,epoch,root,key,reader_id,reader_key)
            return ControlChange(key=key,source_id=SOURCE,epoch=epoch,root_sha256=root,
                lease=lease,fence=MongoControlFence(database,lease),clock=time.time,
                read_history=history,upload=lambda blob:upload_record(blob,key,SOURCE,writer_id,writer_key),admit=admit)
        return JournaledControls(database,coordinator)
    except Exception:raise unavailable() from None


class JournaledControls:
    def __init__(self,database,coordinator):self.db=database;self.coordinator=coordinator

    def reconcile(self):
        """Operator-only service method; not called by requests or scheduler."""
        from .control_verify import SourceVerifier
        try:return self.coordinator().reconcile(verifier_factory=lambda state:SourceVerifier(self.db,state))
        except Exception:raise unavailable() from None

    def _run(self,build,mutate,verify):
        try:result=self.coordinator().run(build,mutate,verify)
        except Exception:raise unavailable() from None
        if isinstance(result,StorageError):raise result
        return result

    def _intent(self,state,op,before,after,*,markers=None,decision=None):
        owner=after['_id'];known={row['_id']:row for row in state['users']}.get(owner)
        projected=project_user(before) if before is not None else None
        if known!=projected:raise ControlChangeError('Source lifecycle differs from the independent journal.')
        return {'operation_id':secrets.token_hex(16),'operation':op,'owner_id':owner,
                'decision_id':decision,'before':projected,'after':project_user(after),'markers':deepcopy(markers or [])}

    def _user(self,owner,session=None):
        row=self.db.users.find_one({'_id':owner},**({'session':session} if session is not None else {}))
        return project_user(row) if row else None

    def _marker(self,key,session=None):
        return self.db.deletion_ledger.find_one({'_id':key},dict.fromkeys(MARKER_FIELDS,1),
            **({'session':session} if session is not None else {}))

    def _private_empty(self,owner,session=None):
        from .role_records import private_records_exist
        return (all(self.db[name].count_documents({'owner_id':owner},limit=1,maxTimeMS=5000,session=session)==0
                    for name in ('decisions','snapshots','import_receipts','import_limits','app_sessions'))
                and not private_records_exist(self.db,owner,session=session))

    def register(self,owner,issuer,subject,email,verified,stamp):
        if self.db.users.find_one({'_id':owner}):return
        after={'_id':owner,'state':'active'}
        def mutate(session):
            self.db.users.insert_one({**after,'issuer':issuer,'subject':subject,'email':email,
                                      'email_verified':verified,'created_at':stamp},session=session)
            return MutationResult(True)
        self._run(lambda state:self._intent(state,'create_user',None,after),mutate,
                  lambda session,intent,applied:applied and self._user(owner,session)==after)

    def request(self,user,request_id,clock=None):
        from .lifecycle import status
        stamp=time.time() if clock is None else clock
        before=self.db.users.find_one({'_id':user['_id']})
        if not before or before.get('state')!='active':raise StorageError(409,'account_changed','Check your account status again.')
        generation=secrets.token_hex(16)
        fields={'state':'pending_deletion','deletion_id':str(request_id),'delete_requested_at':stamp,
                'delete_after':stamp+RECOVERY_SECONDS,'lifecycle_version':generation,
                'deletion_notice':{'id':str(request_id),'status':'queued','attempts':0,'next_attempt':stamp}}
        after={**before,**fields}
        def mutate(session):
            row=self.db.users.find_one_and_update({'_id':user['_id'],'state':'active',
                'lifecycle_version':user.get('lifecycle_version')},{'$set':fields},
                return_document=ReturnDocument.AFTER,session=session)
            if not row:return MutationResult(False,StorageError(409,'account_changed','Sign in and check your account status again.'))
            self.db.app_sessions.delete_many({'owner_id':user['_id'],'lifecycle_version':user.get('lifecycle_version')},session=session)
            return MutationResult(True,status(row,stamp))
        return self._run(lambda state:self._intent(state,'request_deletion',before,after),mutate,
                         lambda session,intent,applied:self._user(user['_id'],session)==(intent['after'] if applied else intent['before']))

    def restore(self,user,clock=None):
        stamp=time.time() if clock is None else clock
        before=self.db.users.find_one({'_id':user['_id']})
        if not before or before.get('state')!='pending_deletion' or stamp>=before.get('delete_after',0):
            raise StorageError(409,'recovery_closed','The recovery window ended or the account changed.')
        after={'_id':user['_id'],'state':'active','restored_at':stamp};generation=secrets.token_hex(16)
        def mutate(session):
            actual=time.time() if clock is None else clock
            row=self.db.users.find_one_and_update({'_id':user['_id'],'state':'pending_deletion',
                'deletion_id':user.get('deletion_id'),'delete_after':{'$gt':actual}},
                {'$set':{'state':'active','restored_at':stamp,'lifecycle_version':generation,'deletion_notice.status':'cancelled'},
                 '$unset':{'delete_after':'','delete_requested_at':'','deletion_id':''}},
                return_document=ReturnDocument.AFTER,session=session)
            if not row:return MutationResult(False,StorageError(409,'recovery_closed','The account was not restored. Check its status again.'))
            self.db.app_sessions.delete_many({'owner_id':user['_id'],'lifecycle_version':user.get('lifecycle_version')},session=session)
            return MutationResult(True,{'restored':True,'message':'Deletion cancelled. Your saved workspaces are available again.'})
        return self._run(lambda state:self._intent(state,'cancel_deletion',before,after),mutate,
                         lambda session,intent,applied:self._user(user['_id'],session)==(intent['after'] if applied else intent['before']))

    def delete_workspace(self,owner,decision_id,expected):
        row=self.db.decisions.find_one({'_id':owner+':'+decision_id,'owner_id':owner})
        if not row:raise StorageError(404,'not_found','This workspace was not found.')
        if row.get('deleted') is True:
            self.check_workspace_cleanup(row)
            from .role_records import assert_supported_database
            assert_supported_database(self.db)
            return  # Idempotent; never invent a new marker.
        if row.get('revision')!=expected:raise StorageError(409,'revision_conflict','Reopen and review the workspace before deleting.')
        user=self.db.users.find_one({'_id':owner})
        if not user or user.get('state')!='active':raise StorageError(403,'account_restricted','This account cannot delete ordinary workspaces.')
        stamp=datetime.now(timezone.utc).isoformat().replace('+00:00','Z')
        marker={'_id':'workspace:'+row['_id'],'kind':'workspace','owner_id':owner,'decision_id':decision_id,'deleted_at':stamp}
        def mutate(session):
            from .role_records import assert_supported_database
            assert_supported_database(self.db,session=session)
            result=self.db.decisions.update_one({'_id':row['_id'],'owner_id':owner,'revision':expected,'deleted':{'$ne':True}},
                {'$set':{'deleted':True,'deleted_at':stamp,'cleanup_checked_at':stamp},'$unset':{'state':''}},session=session)
            if not result.matched_count:return MutationResult(False,StorageError(409,'revision_conflict','The workspace changed before deletion.'))
            self.db.deletion_ledger.update_one({'_id':marker['_id']},{'$setOnInsert':marker},upsert=True,session=session)
            self.db.snapshots.delete_many({'owner_id':owner,'decision_id':decision_id},session=session)
            return MutationResult(True)
        def verify(session,intent,applied):
            from .role_records import assert_supported_database
            assert_supported_database(self.db,session=session)
            current=self.db.decisions.find_one({'_id':row['_id'],'owner_id':owner},session=session)
            if self._user(owner,session)!=intent['before']:return False
            if applied:return (current is not None and current.get('deleted') is True and 'state' not in current and
                               self._marker(marker['_id'],session)==marker and
                               self.db.snapshots.count_documents({'owner_id':owner,'decision_id':decision_id},session=session)==0)
            return current is not None and current.get('deleted') is not True and current.get('revision')!=expected and self._marker(marker['_id'],session) is None
        return self._run(lambda state:self._intent(state,'workspace_delete',user,user,markers=[marker],decision=decision_id),mutate,verify)

    def check_workspace_cleanup(self,row):
        try:
            state=self.coordinator().current_state()
            marker={r['_id']:r for r in state['deletion_ledger']}.get('workspace:'+row['_id'])
            if not marker or marker.get('owner_id')!=row['owner_id'] or marker.get('decision_id')!=row['id']:
                raise ControlChangeError('Workspace suppression is not independently preserved.')
        except Exception:raise unavailable() from None

    def purge_due(self,delete_identity,limit=25,clock=None,progress=None,should_continue=None):
        stamp=time.time() if clock is None else clock;counts={'completed':0,'retry_pending':0}
        candidates=self.db.users.find({'$or':[{'state':'pending_deletion','delete_after':{'$lte':stamp}},
                                               {'state':'purging'}]}).limit(limit).max_time_ms(5000)
        for original in candidates:
            if should_continue and not should_continue():break
            if progress:progress()
            owner=original['_id'];lease=secrets.token_hex(16)
            try:
                if original['state']=='pending_deletion':
                    marker={'_id':'account:'+owner,'kind':'account','owner_id':owner,'delete_after':original['delete_after'],
                            'requested_at':original['delete_requested_at'],'active_purged_at':stamp,
                            'backup_removal_due':stamp+RECOVERY_SECONDS}
                    after={**original,'state':'purging'}
                    def mutate(session):
                        row=self.db.users.find_one_and_update({'_id':owner,'state':'pending_deletion',
                            'deletion_id':original['deletion_id'],'delete_after':{'$lte':stamp}},
                            {'$set':{'state':'purging','purge_lease':lease,'purge_lease_until':stamp+180},
                             '$unset':{'email':'','email_verified':'','deletion_notice':''}},return_document=ReturnDocument.AFTER,session=session)
                        if not row:return MutationResult(False,False)
                        self.db.deletion_ledger.update_one({'_id':marker['_id']},{'$setOnInsert':marker},upsert=True,session=session)
                        for name in ('decisions','snapshots','import_receipts','import_limits','app_sessions'):
                            self.db[name].delete_many({'owner_id':owner},session=session)
                        from .role_records import cleanup_database
                        cleanup_database(self.db,owner,session=session)
                        return MutationResult(True,True)
                    def verify(session,intent,applied):
                        if self._user(owner,session)!=(intent['after'] if applied else intent['before']):return False
                        return (not applied or (self._marker(marker['_id'],session)==marker
                                               and self._private_empty(owner,session)))
                    if not self._run(lambda state:self._intent(state,'begin_purge',original,after,markers=[marker]),mutate,verify):continue
                else:
                    row=self.db.users.find_one_and_update({'_id':owner,'state':'purging','deletion_id':original['deletion_id'],
                        '$or':[{'purge_lease_until':{'$lte':stamp}},{'purge_lease_until':{'$exists':False}}]},
                        {'$set':{'purge_lease':lease,'purge_lease_until':stamp+180}},return_document=ReturnDocument.AFTER)
                    if not row:continue
                current=self.db.users.find_one({'_id':owner,'state':'purging','purge_lease':lease})
                if not current:raise ControlChangeError('Account purge lease changed.')
                from .role_records import cleanup_database
                cleanup_database(self.db,owner)
                state=self.coordinator().current_state()
                if {r['_id']:r for r in state['users']}.get(owner)!=project_user(current):raise ControlChangeError('Purge policy differs.')
                marker=self._marker('account:'+owner)
                if (not marker or 'active_purged_at' not in marker or 'backup_removal_due' not in marker or
                        marker!={r['_id']:r for r in state['deletion_ledger']}.get('account:'+owner)):
                    raise ControlChangeError('Purge cutoff differs.')
                if not self._private_empty(owner):
                    raise ControlChangeError('Private account records still require verified cleanup.')
                if progress:progress()
                delete_identity(current['subject'])
                finished=time.time() if clock is None else clock
                completed={**marker,'completed_at':finished}
                after={'_id':owner,'state':'deleted'}
                def finish_mutation(session):
                    if not self._private_empty(owner,session):
                        raise ControlChangeError('Private account records still require verified cleanup.')
                    result=self.db.users.replace_one({'_id':owner,'state':'purging','deletion_id':current['deletion_id'],'purge_lease':lease},
                        {**after,'deleted_at':finished,'lifecycle_version':secrets.token_hex(16)},session=session)
                    if not result.matched_count:return MutationResult(False,False)
                    self.db.deletion_ledger.update_one({'_id':completed['_id']},{'$set':{'completed_at':finished}},session=session)
                    return MutationResult(True,True)
                def finish_verify(session,intent,applied):
                    return (self._private_empty(owner,session) and
                            self._user(owner,session)==(intent['after'] if applied else intent['before']) and
                            self._marker(completed['_id'],session)==(completed if applied else marker))
                if self._run(lambda state:self._intent(state,'finish_purge',current,after,markers=[completed]),finish_mutation,finish_verify):counts['completed']+=1
            except Exception:
                self.db.users.update_one({'_id':owner,'state':'purging','purge_lease':lease},{'$set':{'purge_lease_until':stamp+60}})
                counts['retry_pending']+=1
            if progress:progress()
        return counts

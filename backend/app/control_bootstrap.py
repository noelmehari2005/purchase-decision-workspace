"""Staged initial journal setup with separate, explicit anchor activation.

Operator must first stop and drain *all* source writers. The acknowledgement
below records that prerequisite; it is not machine proof of deployment state.
The installed fail-closed anchor is additional protection, not a drain barrier
against an old process that already passed its legacy configuration checks.
"""
import time

from .backup_controls import read_control_rows,seal_controls
from .control_change import ControlChangeError
from .control_fence import ANCHOR
from . import control_journal as journal

STOPPED_CONFIRMATION='ALL STAGING WRITERS STOPPED AND DRAINED'


class ControlBootstrap:
    def __init__(self,*,key,source_id,lease,fence,upload,read_history,clock=time.time):
        if not isinstance(key,bytes) or len(key)!=32 or not isinstance(source_id,str) or not source_id:
            raise ControlChangeError('Initial control setup configuration rejected.')
        self.key=key;self.source=source_id;self.lease=lease;self.fence=fence
        self.upload=upload;self.read_history=read_history;self.clock=clock

    def _owned(self,action):
        acquired=False
        try:
            if not self.lease.acquire():raise ControlChangeError('Another control operation is in progress.')
            acquired=True
            return action()
        except ControlChangeError:raise
        except Exception:
            raise ControlChangeError('Initial control setup not confirmed; inspect before retrying.') from None
        finally:
            if acquired:
                try:self.lease.release()
                except Exception:pass

    def _candidate(self):
        anchor=self.fence.read_anchor()
        if not isinstance(anchor,dict) or anchor.get('phase') not in ('bootstrap_pending','staged'):
            raise ControlChangeError('A staged setup candidate is required.')
        blob=anchor.get('baseline_blob')
        state=journal.inspect_history([blob],self.key,self.source,anchor.get('root_sha256'),clock=self.clock())
        if (state['epoch']!=anchor.get('epoch') or state['head_sha256']!=anchor.get('head_sha256') or
                type(anchor.get('next_sequence')) is not int or
                anchor.get('next_sequence')!=1):raise ControlChangeError('Initial control setup pins differ.')
        return anchor,blob,state

    @staticmethod
    def _status(anchor,verified=False):
        return {'epoch':anchor['epoch'],'root_sha256':anchor['root_sha256'],
                'baseline_verified':verified,'live_access_enabled':False,'offline_restore_authorized':False}

    def prepare(self,confirmation):
        if confirmation!=STOPPED_CONFIRMATION:
            raise ControlChangeError('Stop and drain source writers before initial setup.')
        def action():
            def transaction(session):
                if self.fence.rows.find_one({'_id':ANCHOR},session=session) is not None:
                    raise ControlChangeError('Initial setup cannot replace an existing control anchor.')
                # Install the fail-closed reservation in the same transaction
                # as the bounded source-policy snapshot. Rollback is atomic.
                self.fence.rows.insert_one({'_id':ANCHOR,'phase':'bootstrap_pending'},session=session)
                users,markers=read_control_rows(self.fence.database,session)
                stamp=self.clock()
                checkpoint=seal_controls(users,markers,self.key,self.source,clock=stamp)
                blob=journal.baseline(checkpoint,self.key,self.source,clock=stamp)
                record=journal.open_record(blob,self.key,self.source,clock=stamp);digest=journal.fingerprint(blob)
                anchor={'epoch':record['epoch'],'root_sha256':digest,'head_sha256':digest,'next_sequence':1,
                        'phase':'bootstrap_pending','baseline_blob':blob,'delivery_started':False,
                        'operator_confirmed_writers_stopped':True}
                self.fence.rows.update_one({'_id':ANCHOR,'phase':'bootstrap_pending'},{'$set':anchor},session=session)
                return self._status(anchor)
            return self.fence._transaction(transaction)
        return self._owned(action)

    def _inspect(self,anchor,blob,state):
        loaded=self.read_history(anchor['epoch'],anchor['root_sha256'])
        if (not isinstance(loaded,dict) or loaded.get('provider_listing_completed') is not True or
                loaded.get('records')!=[blob]):
            raise ControlChangeError('Exact independent baseline was not observed.')
        def transaction(session):
            current=self.fence.rows.find_one({'_id':ANCHOR},session=session)
            if current!={'_id':ANCHOR,**anchor}:raise ControlChangeError('Initial setup anchor changed.')
            users,markers=read_control_rows(self.fence.database,session)
            if ({row['_id']:row for row in users}!={row['_id']:row for row in state['users']} or
                    {row['_id']:row for row in markers}!={row['_id']:row for row in state['deletion_ledger']}):
                raise ControlChangeError('Source policy changed during initial setup; remain blocked.')
            result=self.fence.rows.update_one({'_id':ANCHOR,'phase':anchor['phase'],
                'root_sha256':anchor['root_sha256'],'epoch':anchor['epoch']},
                {'$set':{'phase':'staged','baseline_verified':True}},session=session)
            if result.matched_count!=1:raise ControlChangeError('Initial setup anchor changed.')
        self.fence._transaction(transaction)
        return self._status(anchor,True)

    def deliver(self):
        """One attempt per candidate; ambiguity requires read-only inspection."""
        def action():
            anchor,blob,state=self._candidate()
            if anchor['phase']!='bootstrap_pending' or anchor.get('delivery_started') is not False:
                raise ControlChangeError('Delivery was already attempted; inspect without uploading again.')
            def reserve(session):
                result=self.fence.rows.update_one({'_id':ANCHOR,'phase':'bootstrap_pending',
                    'epoch':anchor['epoch'],'root_sha256':anchor['root_sha256'],'delivery_started':False},
                    {'$set':{'delivery_started':True}},session=session)
                if result.matched_count!=1:raise ControlChangeError('Initial delivery reservation changed.')
            self.fence._transaction(reserve)
            receipt=self.upload(blob)
            if (not isinstance(receipt,dict) or receipt.get('upload_acknowledged') is not True or
                    receipt.get('sha256')!=anchor['root_sha256'] or receipt.get('bytes')!=len(blob) or
                    receipt.get('file_name')!='controls/'+anchor['epoch']+'/'+anchor['root_sha256']+'.pdwcontrol'):
                raise ControlChangeError('Initial delivery acknowledgement rejected.')
            self.lease.renew();anchor['delivery_started']=True
            return self._inspect(anchor,blob,state)
        return self._owned(action)

    def inspect(self):
        """Resolve an accepted-but-unacknowledged upload, never repeat it."""
        def action():
            anchor,blob,state=self._candidate()
            if anchor.get('delivery_started') is not True:
                raise ControlChangeError('No initial delivery attempt is recorded.')
            self.lease.renew()
            return self._inspect(anchor,blob,state)
        return self._owned(action)

    def activate(self,epoch,root_sha256,confirmation):
        """Ready the verified anchor only; does not deploy or start any writer.

        New pins must be saved independently and all writers must remain stopped
        until matching deployment configuration is installed. No auto-discovery
        or timeout retry can select/replace a baseline here.
        """
        if confirmation!=STOPPED_CONFIRMATION:
            raise ControlChangeError('Stop and drain source writers before initial activation.')
        def action():
            anchor,blob,state=self._candidate()
            if (anchor['phase']!='staged' or anchor.get('baseline_verified') is not True or
                    anchor.get('delivery_started') is not True or anchor['epoch']!=epoch or
                    anchor['root_sha256']!=root_sha256):
                raise ControlChangeError('Verified staged baseline and independently saved pins required.')
            loaded=self.read_history(epoch,root_sha256)
            if (not isinstance(loaded,dict) or loaded.get('provider_listing_completed') is not True or
                    loaded.get('records')!=[blob]):
                raise ControlChangeError('Exact independent baseline is no longer confirmed.')
            self.lease.renew()
            def transaction(session):
                current=self.fence.rows.find_one({'_id':ANCHOR},session=session)
                if current!={'_id':ANCHOR,**anchor}:raise ControlChangeError('Initial setup anchor changed.')
                users,markers=read_control_rows(self.fence.database,session)
                if ({r['_id']:r for r in users}!={r['_id']:r for r in state['users']} or
                        {r['_id']:r for r in markers}!={r['_id']:r for r in state['deletion_ledger']}):
                    raise ControlChangeError('Source policy changed; initial activation must stay blocked.')
                new={'_id':ANCHOR,'epoch':epoch,'root_sha256':root_sha256,
                     'head_sha256':root_sha256,'next_sequence':1,'phase':'ready'}
                result=self.fence.rows.replace_one({'_id':ANCHOR,'phase':'staged','epoch':epoch,
                    'root_sha256':root_sha256},new,session=session)
                if result.matched_count!=1:raise ControlChangeError('Initial setup anchor changed.')
            self.fence._transaction(transaction)
            return {**self._status(anchor,True),'journal_ready':True,'configuration_switch_required':True}
        return self._owned(action)

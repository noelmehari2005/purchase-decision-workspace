"""Explicit, staged journal rotation; no scheduler or provider deletion rule.

All source writers must be stopped/drained by the operator. The existing
epoch is never overwritten. An uncertain delivery is inspected, not retried.
Switching pins is a separate fenced operation after independent pin saving.
"""
from copy import deepcopy

from .backup_controls import read_control_rows,seal_controls
from .control_bootstrap import ControlBootstrap,STOPPED_CONFIRMATION
from .control_change import ControlChangeError
from .control_fence import ANCHOR
from . import control_journal as journal

CORE=('epoch','root_sha256','head_sha256','next_sequence')


def policy_equal(left,right):
    return all({row['_id']:row for row in left[name]}=={row['_id']:row for row in right[name]}
               for name in ('users','deletion_ledger'))


class ControlRotation(ControlBootstrap):
    def __init__(self,*,epoch,root_sha256,**kwargs):
        super().__init__(**kwargs)
        if not journal._hex(epoch,32) or not journal._hex(root_sha256,64):
            raise ControlChangeError('Existing independently pinned epoch/root required.')
        self.epoch=epoch;self.root=root_sha256

    def _anchor(self,phases):
        anchor=self.fence.read_anchor()
        if (not isinstance(anchor,dict) or anchor.get('epoch')!=self.epoch or
                anchor.get('root_sha256')!=self.root or anchor.get('phase') not in phases):
            raise ControlChangeError('Rotation anchor or existing pins differ.')
        return anchor

    def _old_state(self,anchor):
        loaded=self.read_history(self.epoch,self.root)
        if not isinstance(loaded,dict) or loaded.get('provider_listing_completed') is not True:
            raise ControlChangeError('Existing history listing was not completed.')
        state=journal.inspect_history(loaded.get('records'),self.key,self.source,self.root,clock=self.clock())
        if (type(anchor.get('next_sequence')) is not int or
                state['epoch']!=self.epoch or state['unresolved_intent'] is not None or
                state['head_sha256']!=anchor.get('head_sha256') or
                state['next_sequence']!=anchor.get('next_sequence')):
            raise ControlChangeError('Existing history has changed or requires reconciliation.')
        return state

    def _source_matches(self,state,session):
        users,markers=read_control_rows(self.fence.database,session)
        if not policy_equal(state,{'users':users,'deletion_ledger':markers}):
            raise ControlChangeError('Source policy differs; rotation must stay blocked.')

    def _replace(self,old,new,session):
        current=self.fence.rows.find_one({'_id':ANCHOR},session=session)
        if current!={'_id':ANCHOR,**old}:raise ControlChangeError('Rotation reservation changed.')
        result=self.fence.rows.replace_one({'_id':ANCHOR,**{k:old[k] for k in CORE},'phase':old['phase']},
                                          {'_id':ANCHOR,**new},session=session)
        if result.matched_count!=1:raise ControlChangeError('Rotation reservation changed.')

    @staticmethod
    def _result(anchor,verified=False):
        candidate=anchor['rotation']
        return {'previous_epoch':anchor['epoch'],'previous_root_sha256':anchor['root_sha256'],
                'epoch':candidate['epoch'],'root_sha256':candidate['root_sha256'],
                'baseline_verified':verified,'configuration_switch_required':True,
                'live_access_enabled':False,'offline_restore_authorized':False}

    def prepare(self,confirmation):
        if confirmation!=STOPPED_CONFIRMATION:
            raise ControlChangeError('Stop and drain source writers before journal rotation.')
        def action():
            anchor=self._anchor(('ready',));state=self._old_state(anchor)
            self.lease.renew()
            def transaction(session):
                self._source_matches(state,session)
                stamp=self.clock()
                checkpoint=seal_controls(state['users'],state['deletion_ledger'],self.key,self.source,clock=stamp)
                blob=journal.baseline(checkpoint,self.key,self.source,clock=stamp)
                record=journal.open_record(blob,self.key,self.source,clock=stamp)
                if record['epoch']==self.epoch:raise ControlChangeError('Rotation must create a new epoch.')
                new={**{k:anchor[k] for k in CORE},'phase':'rotation_pending','rotation':{
                    'epoch':record['epoch'],'root_sha256':journal.fingerprint(blob),'baseline_blob':blob,
                    'delivery_started':False,'operator_confirmed_writers_stopped':True}}
                self._replace(anchor,new,session)
                return self._result(new)
            return self.fence._transaction(transaction)
        return self._owned(action)

    def _verified(self,anchor):
        candidate=anchor.get('rotation')
        if not isinstance(candidate,dict) or candidate.get('delivery_started') is not True:
            raise ControlChangeError('No rotation delivery attempt recorded.')
        blob=candidate.get('baseline_blob');root=candidate.get('root_sha256')
        state=journal.inspect_history([blob],self.key,self.source,root,clock=self.clock())
        if state['epoch']!=candidate.get('epoch') or state['epoch']==self.epoch:
            raise ControlChangeError('Rotation candidate pins differ.')
        old=self._old_state(anchor)
        if not policy_equal(state,old):raise ControlChangeError('Rotation candidate changed lifecycle policy.')
        loaded=self.read_history(state['epoch'],root)
        if (not isinstance(loaded,dict) or loaded.get('provider_listing_completed') is not True or
                loaded.get('records')!=[blob]):raise ControlChangeError('Exact new baseline was not independently observed.')
        return state

    def _stage(self,anchor):
        state=self._verified(anchor);self.lease.renew()
        def transaction(session):
            self._source_matches(state,session)
            self._replace(anchor,{**anchor,'phase':'rotation_staged'},session)
        self.fence._transaction(transaction)
        return self._result(anchor,True)

    def deliver(self):
        def action():
            anchor=self._anchor(('rotation_pending',));candidate=anchor.get('rotation')
            if not isinstance(candidate,dict) or candidate.get('delivery_started') is not False:
                raise ControlChangeError('Rotation delivery already attempted; inspect without repeating it.')
            # Revalidate the candidate before claiming its single attempt.
            blob=candidate.get('baseline_blob')
            state=journal.inspect_history([blob],self.key,self.source,candidate.get('root_sha256'),clock=self.clock())
            if state['epoch']!=candidate.get('epoch'):raise ControlChangeError('Rotation candidate pins differ.')
            attempted={**anchor,'rotation':{**candidate,'delivery_started':True}}
            self.fence._transaction(lambda session:self._replace(anchor,attempted,session))
            receipt=self.upload(blob);digest=journal.fingerprint(blob)
            if (not isinstance(receipt,dict) or receipt.get('upload_acknowledged') is not True or
                    receipt.get('sha256')!=digest or receipt.get('bytes')!=len(blob) or
                    receipt.get('file_name')!='controls/'+candidate['epoch']+'/'+digest+'.pdwcontrol'):
                raise ControlChangeError('Rotation upload acknowledgement rejected.')
            self.lease.renew()
            return self._stage(attempted)
        return self._owned(action)

    def inspect(self):
        return self._owned(lambda:self._stage(self._anchor(('rotation_pending','rotation_staged'))))

    def switch(self,epoch,root_sha256,confirmation):
        """Switch the database anchor only; does not edit deployment settings.

        Caller must independently save the new pins and keep all writers stopped
        while matching deployment configuration is installed. No auto-selection.
        """
        if confirmation!=STOPPED_CONFIRMATION:
            raise ControlChangeError('Stop and drain source writers before switching journal pins.')
        def action():
            anchor=self._anchor(('rotation_staged',));candidate=anchor['rotation']
            if epoch!=candidate['epoch'] or root_sha256!=candidate['root_sha256']:
                raise ControlChangeError('Independently saved new rotation pins do not match.')
            state=self._verified(anchor);self.lease.renew()
            def transaction(session):
                self._source_matches(state,session)
                new={'epoch':epoch,'root_sha256':root_sha256,'head_sha256':root_sha256,'next_sequence':1,
                     'phase':'ready','rotation_predecessor':{k:anchor[k] for k in CORE}}
                self._replace(anchor,new,session)
            self.fence._transaction(transaction)
            return {**self._result(anchor,True),'journal_ready':True}
        return self._owned(action)

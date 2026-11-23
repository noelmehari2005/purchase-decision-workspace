"""Fenced automatic epoch handover backed by an independent current registry.

Only guarded lifecycle writers may be present after the initial drained rollout.
This does not automatically restore data or treat an old DB snapshot as current.
"""
from copy import deepcopy
import time

from .backup_controls import read_control_rows,seal_controls
from .backup_staging import SOURCE
from .control_bootstrap import ControlBootstrap,STOPPED_CONFIRMATION
from .control_change import ControlChangeError
from .control_fence import ANCHOR
from .control_registry import initial_pointer,next_pointer,validate_pointer
from .control_rotation import ControlRotation,CORE,policy_equal
from . import control_journal as journal

ROTATE_SECONDS=86400
ROTATE_RECORDS=101
MAX_UPLOAD_ATTEMPTS=3


class AutomaticRotation(ControlRotation):
    def __init__(self,*,registry,**kwargs):
        super().__init__(**kwargs);self.registry=registry
        if self.source!=SOURCE:raise ControlChangeError('Automatic rotation source rejected.')

    def _registered(self,anchor):
        pointer=validate_pointer(anchor.get('registry_pointer'))
        if pointer['epoch']!=anchor['epoch'] or pointer['root_sha256']!=anchor['root_sha256']:
            raise ControlChangeError('Registered source epoch differs.')
        return pointer

    def _prepare_automatic(self,anchor,pointer):
        state=self._old_state(anchor);self.lease.renew()
        def transaction(session):
            self._source_matches(state,session)
            stamp=self.clock()
            checkpoint=seal_controls(state['users'],state['deletion_ledger'],self.key,self.source,clock=stamp)
            blob=journal.baseline(checkpoint,self.key,self.source,clock=stamp)
            epoch=journal.open_record(blob,self.key,self.source,clock=stamp)['epoch'];root=journal.fingerprint(blob)
            publication=next_pointer(pointer,epoch,root,anchor['head_sha256'],anchor['next_sequence'])
            new={**{k:anchor[k] for k in CORE},'phase':'auto_rotating','registry_pointer':pointer,
                 'auto_rotation':{'baseline_blob':blob,'pointer':publication,'captured_at':stamp,'upload_attempts':0}}
            self._replace(anchor,new,session)
            return new
        return self.fence._transaction(transaction)

    def _new_state(self,anchor):
        candidate=anchor.get('auto_rotation')
        if not isinstance(candidate,dict):raise ControlChangeError('Automatic rotation candidate missing.')
        pointer=validate_pointer(candidate.get('pointer'));previous=self._registered(anchor)
        expected=next_pointer(previous,pointer['epoch'],pointer['root_sha256'],anchor['head_sha256'],anchor['next_sequence'])
        if expected!=pointer:raise ControlChangeError('Automatic rotation lineage differs.')
        blob=candidate.get('baseline_blob')
        state=journal.inspect_history([blob],self.key,self.source,pointer['root_sha256'],clock=self.clock())
        attempts=candidate.get('upload_attempts')
        if (state['epoch']!=pointer['epoch'] or candidate.get('captured_at')!=state['baseline_captured_at'] or
                type(attempts) is not int or not 0<=attempts<=MAX_UPLOAD_ATTEMPTS):
            raise ControlChangeError('Automatic rotation candidate rejected.')
        return pointer,blob,state

    def _observed(self,pointer,blob):
        loaded=self.read_history(pointer['epoch'],pointer['root_sha256'])
        if (not isinstance(loaded,dict) or loaded.get('provider_listing_completed') is not True or
                loaded.get('records')!=[blob]):raise ControlChangeError('Exact automatic baseline was not independently observed.')

    def _resume(self,anchor):
        pointer,blob,state=self._new_state(anchor);previous=self._registered(anchor)
        registered=self.registry.read()
        if registered not in (previous,pointer):raise ControlChangeError('Independent epoch advanced unexpectedly.')
        old=self._old_state(anchor)
        if not policy_equal(state,old):raise ControlChangeError('Automatic rotation changed source policy.')
        observed=False
        if anchor['auto_rotation']['upload_attempts']:
            try:self._observed(pointer,blob);observed=True
            except Exception:pass
        if not observed:
            if anchor['auto_rotation']['upload_attempts']>=MAX_UPLOAD_ATTEMPTS:
                raise ControlChangeError('Automatic baseline delivery needs operator attention.')
            attempted=deepcopy(anchor);attempted['auto_rotation']['upload_attempts']+=1
            # Persist the exact ciphertext before any attempt. A repeat can
            # create only byte-identical object versions, never another epoch.
            self.fence._transaction(lambda session:self._replace(anchor,attempted,session))
            anchor=attempted;self.lease.renew()
            receipt=self.upload(blob);digest=journal.fingerprint(blob)
            if (not isinstance(receipt,dict) or receipt.get('upload_acknowledged') is not True or
                    receipt.get('sha256')!=digest or receipt.get('bytes')!=len(blob) or
                    receipt.get('file_name')!='controls/'+pointer['epoch']+'/'+digest+'.pdwcontrol'):
                raise ControlChangeError('Automatic baseline delivery not confirmed.')
            self._observed(pointer,blob)
        # Old policy must still be the sealed ready head. A late orphan or a
        # fork is an error here, not silently selected away.
        if not policy_equal(self._old_state(anchor),state):raise ControlChangeError('Old policy changed during handover.')
        self.lease.renew()
        def confirm(session):
            self._source_matches(state,session)
            self._replace(anchor,anchor,session)
        self.fence._transaction(confirm)
        if registered!=pointer:self.registry.publish(pointer)
        if self.registry.read()!=pointer:raise ControlChangeError('Current independent epoch was not confirmed.')
        self.lease.renew()
        def finish(session):
            self._source_matches(state,session)
            new={'epoch':pointer['epoch'],'root_sha256':pointer['root_sha256'],
                 'head_sha256':pointer['root_sha256'],'next_sequence':1,'phase':'ready',
                 'registry_pointer':pointer,'epoch_started_at':state['baseline_captured_at'],
                 'rotation_predecessor':{k:anchor[k] for k in CORE}}
            self._replace(anchor,new,session)
        self.fence._transaction(finish)
        return {'status':'ok','rotated':True,'registry_verified':True,'offline_restore_authorized':False}

    def run_automatic(self):
        def action():
            anchor=self._anchor(('ready','auto_rotating'));pointer=self._registered(anchor)
            if anchor['phase']=='auto_rotating':return self._resume(anchor)
            if self.registry.read()!=pointer:raise ControlChangeError('Independent current epoch differs; source access must stay blocked.')
            stamp=self.clock();started=anchor.get('epoch_started_at')
            if (type(started) not in (int,float) or not 0<=stamp-started or
                    type(anchor.get('next_sequence')) is not int):
                raise ControlChangeError('Automatic epoch timing or sequence rejected.')
            if stamp-started<ROTATE_SECONDS and anchor['next_sequence']<ROTATE_RECORDS:
                # Cheap scheduler check: no B2 history download when not due.
                return {'status':'ok','rotated':False,'registry_verified':True,'offline_restore_authorized':False}
            return self._resume(self._prepare_automatic(anchor,pointer))
        return self._owned(action)


class AutomaticBootstrap(ControlBootstrap):
    def __init__(self,*,registry,**kwargs):
        super().__init__(**kwargs);self.registry=registry
        if self.source!=SOURCE:raise ControlChangeError('Automatic bootstrap source rejected.')

    def activate_registered(self,epoch,root,confirmation):
        if confirmation!=STOPPED_CONFIRMATION:
            raise ControlChangeError('Initial automatic rollout requires stopped and drained writers.')
        def action():
            anchor=self.fence.read_anchor()
            if (not isinstance(anchor,dict) or anchor.get('phase') not in ('staged','auto_initializing') or
                    anchor.get('baseline_verified') is not True or anchor.get('epoch')!=epoch or
                    anchor.get('root_sha256')!=root or anchor.get('delivery_started') is not True or
                    anchor.get('head_sha256')!=root or
                    type(anchor.get('next_sequence')) is not int or anchor['next_sequence']!=1):
                raise ControlChangeError('Verified initial automatic candidate required.')
            blob=anchor.get('baseline_blob');state=journal.inspect_history([blob],self.key,self.source,root,clock=self.clock())
            if state['epoch']!=epoch:raise ControlChangeError('Initial candidate epoch differs.')
            loaded=self.read_history(epoch,root)
            if (not isinstance(loaded,dict) or loaded.get('provider_listing_completed') is not True or loaded.get('records')!=[blob]):
                raise ControlChangeError('Initial independent baseline missing.')
            pointer=initial_pointer(epoch,root);registered=self.registry.read()
            if registered is not None and registered!=pointer:raise ControlChangeError('Independent registry is already initialized differently.')
            def replace(old,new,session):
                if self.fence.rows.find_one({'_id':ANCHOR},session=session)!={'_id':ANCHOR,**old}:
                    raise ControlChangeError('Initial automatic reservation changed.')
                users,markers=read_control_rows(self.fence.database,session)
                if not policy_equal(state,{'users':users,'deletion_ledger':markers}):
                    raise ControlChangeError('Initial automatic source policy differs.')
                result=self.fence.rows.replace_one({'_id':ANCHOR,'phase':old['phase'],'epoch':epoch,'root_sha256':root},
                                                   {'_id':ANCHOR,**new},session=session)
                if result.matched_count!=1:raise ControlChangeError('Initial automatic reservation changed.')
            pending={**anchor,'phase':'auto_initializing','registry_pointer':pointer}
            self.lease.renew();self.fence._transaction(lambda session:replace(anchor,pending,session))
            if registered is None:self.registry.publish(pointer)
            if self.registry.read()!=pointer:raise ControlChangeError('Initial independent publication not confirmed.')
            self.lease.renew()
            ready={**{k:anchor[k] for k in CORE},'phase':'ready','registry_pointer':pointer,
                   'epoch_started_at':state['baseline_captured_at']}
            self.fence._transaction(lambda session:replace(pending,ready,session))
            return {'journal_ready':True,'registry_verified':True,'configuration_switch_required':True,
                    'live_access_enabled':False,'offline_restore_authorized':False}
        return self._owned(action)

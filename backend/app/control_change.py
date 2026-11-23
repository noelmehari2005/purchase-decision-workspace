"""Write-ahead delivery coordinator, dependency-injected and not wired to routes.

The fence adapter must atomically check ownership and apply/verify local effects
in one transaction. No upload acknowledgement or local mutation is retried here.
"""
from dataclasses import dataclass
import re

from .backup_archive import BackupError
from . import control_journal as journal


class ControlChangeError(BackupError):pass


@dataclass(frozen=True)
class MutationResult:
    applied:bool
    value:object=None


class ControlChange:
    """Serialize inspect → prepare → local transaction → commit/definite abort.

    read_history() and upload() are narrow bound transport adapters, never shell
    commands. fence owns the persistent state and mandatory transaction checks.
    Reconciliation is explicit and requires a transaction-bound source verifier.
    This class cannot bootstrap or authorize a restore.
    """
    def __init__(self,*,key,source_id,epoch,root_sha256,lease,fence,read_history,upload,clock,admit=None):
        if (not isinstance(key,bytes) or len(key)!=32 or not isinstance(source_id,str) or not source_id or
                not isinstance(epoch,str) or re.fullmatch('[0-9a-f]{32}',epoch) is None or
                not isinstance(root_sha256,str) or re.fullmatch('[0-9a-f]{64}',root_sha256) is None):
            raise ControlChangeError('Control change configuration rejected.')
        self.key=key;self.source=source_id;self.epoch=epoch;self.root=root_sha256
        self.lease=lease;self.fence=fence;self.read_history=read_history;self.upload=upload;self.clock=clock
        self.admit=admit

    def _deliver(self,blob):
        receipt=self.upload(blob)
        digest=journal.fingerprint(blob)
        if (not isinstance(receipt,dict) or receipt.get('upload_acknowledged') is not True or
                receipt.get('sha256')!=digest or receipt.get('file_name')!='controls/'+self.epoch+'/'+digest+'.pdwcontrol' or
                type(receipt.get('bytes')) is not int or receipt['bytes']!=len(blob)):
            raise ControlChangeError('Control delivery acknowledgement rejected.')

    def _ready(self):
        anchor=self.fence.read_anchor()
        if (not isinstance(anchor,dict) or anchor.get('phase')!='ready' or anchor.get('epoch')!=self.epoch or
                anchor.get('root_sha256')!=self.root):
            raise ControlChangeError('Control journal is not ready; operator reconciliation is required.')
        loaded=self.read_history()
        if not isinstance(loaded,dict) or loaded.get('provider_listing_completed') is not True:
            raise ControlChangeError('Independent control listing was not completed.')
        blobs=loaded.get('records')
        state=journal.inspect_history(blobs,self.key,self.source,self.root,clock=self.clock())
        if (state['epoch']!=self.epoch or state['unresolved_intent'] is not None or
                state['head_sha256']!=anchor.get('head_sha256') or
                state['next_sequence']!=anchor.get('next_sequence')):
            raise ControlChangeError('Control history differs from its anchor; reconciliation is required.')
        return anchor,blobs,state

    def current_state(self):
        """Read-only guard for external identity cleanup, never restore authority."""
        acquired=False
        try:
            if not self.lease.acquire():raise ControlChangeError('Another control change is in progress.')
            acquired=True
            return self._ready()[2]
        except ControlChangeError:raise
        except Exception:raise ControlChangeError('Control policy could not be verified.') from None
        finally:
            if acquired:
                try:self.lease.release()
                except Exception:pass

    def reconcile(self,verify=None,*,verifier_factory=None):
        """Finish one interrupted operation, without rerunning its mutation.

        Trusted verify(session, intent, applied) must inspect the actual source
        using that session. The persistent transaction outcome selects which
        state must be proven; remote intent alone never establishes an effect.
        This is an internal adapter, not an exposed operator endpoint.
        """
        acquired=False
        try:
            if not self.lease.acquire():raise ControlChangeError('Another control change is in progress.')
            acquired=True
            anchor=self.fence.read_anchor()
            if (not isinstance(anchor,dict) or anchor.get('epoch')!=self.epoch or
                    anchor.get('root_sha256')!=self.root):
                raise ControlChangeError('Control reconciliation pins rejected.')
            loaded=self.read_history()
            if not isinstance(loaded,dict) or loaded.get('provider_listing_completed') is not True:
                raise ControlChangeError('Independent control listing was not completed.')
            blobs=loaded.get('records')
            state=journal.inspect_history(blobs,self.key,self.source,self.root,clock=self.clock())
            if state['epoch']!=self.epoch:raise ControlChangeError('Control reconciliation epoch rejected.')
            sequence=anchor.get('next_sequence')
            if type(sequence) is not int or not 1<=sequence<=len(blobs):
                raise ControlChangeError('Control reconciliation sequence rejected.')
            if journal.fingerprint(blobs[sequence-1])!=anchor.get('head_sha256'):
                raise ControlChangeError('Control reconciliation anchor differs from history.')
            if anchor.get('phase')=='ready':
                if sequence==len(blobs) and state['unresolved_intent'] is None:
                    return {'reconciled':False,'offline_restore_authorized':False}
                # Delivery can succeed before reserve. Only a single next
                # prepare may be adopted; a completed remote operation with an
                # older ready anchor is inconsistent, never guessed forward.
                if len(blobs)!=sequence+1 or state['unresolved_intent'] is None:
                    raise ControlChangeError('Ready anchor has unexpected later history.')
                intent=state['unresolved_intent']
                self.lease.renew()
                reservation=self.fence.reserve(anchor,journal.fingerprint(blobs[-1]),
                    intent['operation_id'],intent['owner_id'])
                phase='prepared'
            else:
                if anchor.get('phase') not in ('prepared','applied','effect_absent'):
                    raise ControlChangeError('Control reconciliation phase rejected.')
                prepared=journal.open_record(blobs[sequence-1],self.key,self.source,clock=self.clock())
                if prepared['kind']!='prepare':raise ControlChangeError('Prepared control record required.')
                intent=prepared['data'];phase=anchor['phase']
                reservation={name:anchor.get(name) for name in
                    ('epoch','root_sha256','head_sha256','next_sequence','operation_id','owner_id')}
                if (reservation['operation_id']!=intent['operation_id'] or
                        reservation['owner_id']!=intent['owner_id'] or len(blobs)>sequence+1):
                    raise ControlChangeError('Control reconciliation operation rejected.')
            kind='commit' if phase=='applied' else 'abort'
            if verifier_factory is not None:
                if verify is not None:raise ControlChangeError('Choose one reconciliation verifier.')
                # The factory receives only the authenticated committed prefix
                # preceding this prepare, never state inferred from its outcome.
                prefix=blobs[:reservation['next_sequence']-1]
                before_state=journal.inspect_history(prefix,self.key,self.source,self.root,clock=self.clock())
                if before_state['unresolved_intent'] is not None:
                    raise ControlChangeError('Reconciliation precondition is unresolved.')
                verify=verifier_factory(before_state)
            if not callable(verify):raise ControlChangeError('Source reconciliation verifier required.')
            ending=None
            if state['unresolved_intent'] is None:
                ending=blobs[-1]
                if journal.open_record(ending,self.key,self.source,clock=self.clock())['kind']!=kind:
                    raise ControlChangeError('Remote outcome contradicts the local transaction.')
            self.lease.renew()
            self.fence.confirm_reconciliation(reservation,intent,phase,verify)
            if ending is None:
                ending=journal.append(blobs,self.key,self.source,self.root,kind,
                    {'operation_id':intent['operation_id'],'prepare_sha256':reservation['head_sha256']},clock=self.clock())
                self._deliver(ending)
            self.lease.renew()
            self.fence.complete(reservation,journal.fingerprint(ending),kind)
            return {'reconciled':True,'outcome':kind,'offline_restore_authorized':False}
        except ControlChangeError:raise
        except Exception:
            raise ControlChangeError('Control reconciliation not confirmed; no mutation was replayed.') from None
        finally:
            if acquired:
                try:self.lease.release()
                except Exception:pass

    def run(self,build_intent,mutate,verify):
        """No bare callback is ever used in place of the transaction fence.

        mutate(session) must return MutationResult. applied=False is reserved
        for a definite no-effect outcome, never an exception or timeout.
        verify(session,intent,applied) must confirm the local result or definite
        unchanged precondition, as appropriate.
        The fence contract is checked by the Mongo adapter, not caller labels.
        """
        acquired=False
        try:
            if not self.lease.acquire():raise ControlChangeError('Another control change is in progress.')
            acquired=True
            anchor,blobs,state=self._ready()
            # Reserve both prepare and outcome capacity before any source
            # effect. Reaching the journal bound after applying a mutation
            # would otherwise make its completion impossible to append.
            if len(blobs)+2>journal.MAX_RECORDS:
                raise ControlChangeError('Control journal rotation is required before another change.')
            if self.admit is not None:self.admit()
            self.lease.renew()
            intent=build_intent(state)
            prepared=journal.append(blobs,self.key,self.source,self.root,'prepare',intent,clock=self.clock())
            # Conservative full-record reserve for the outcome, including its
            # authenticated envelope. It also covers timestamp encoding growth.
            outcome_reserve=journal.MAX_BYTES+len(journal.MAGIC)+28
            if sum(map(len,blobs))+len(prepared)+outcome_reserve>journal.MAX_HISTORY_BYTES:
                raise ControlChangeError('Control journal byte capacity requires rotation before another change.')
            self._deliver(prepared)
            # An expired owner cannot apply local effects after remote delivery.
            self.lease.renew()
            reservation=self.fence.reserve(anchor,journal.fingerprint(prepared),intent['operation_id'],intent['owner_id'])
            # Adapter owns the session, majority transaction, fencing and verifier.
            outcome=self.fence.apply(reservation,intent,mutate,verify)
            if not isinstance(outcome,MutationResult) or type(outcome.applied) is not bool:
                raise ControlChangeError('Local control outcome was not confirmed.')
            self.lease.renew()
            kind='commit' if outcome.applied else 'abort'
            ending=journal.append([*blobs,prepared],self.key,self.source,self.root,kind,
                {'operation_id':intent['operation_id'],'prepare_sha256':journal.fingerprint(prepared)},clock=self.clock())
            self._deliver(ending)
            self.lease.renew()
            self.fence.complete(reservation,journal.fingerprint(ending),kind)
            return outcome.value
        except ControlChangeError:raise
        except Exception:
            # Never turn an ambiguous provider/database exception into an abort.
            raise ControlChangeError('Control change not confirmed; operator reconciliation may be required.') from None
        finally:
            if acquired:
                try:self.lease.release()
                except Exception:
                    # Expiry/owner fencing remains authoritative. Do not leak an
                    # exception or replace a safely recorded outcome with details.
                    pass

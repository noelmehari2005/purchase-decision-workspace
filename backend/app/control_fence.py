"""Mandatory Mongo transaction fence for the control coordinator prototype.

No bootstrap, live route or environment activation is installed here. Replica
set transaction support is required; standalone Mongo never gets a fallback.
"""
import time
import pymongo

from pymongo.read_concern import ReadConcern
from pymongo.write_concern import WriteConcern

from .control_change import ControlChangeError,MutationResult
from .maintenance_lease import LEASE_SECONDS

ANCHOR='active-control-journal'


class MongoControlFence:
    def __init__(self,database,lease,*,clock=time.time):
        self.database=database;self.rows=database.control_journal_state;self.lease=lease;self.clock=clock

    def read_anchor(self):
        return self.rows.find_one({'_id':ANCHOR},{'_id':0})

    def _guard(self,session):
        stamp=self.clock()
        result=self.database.maintenance_locks.update_one(
            {'_id':self.lease.name,'owner':self.lease.owner,'lease_until':{'$gt':stamp}},
            {'$set':{'lease_until':stamp+LEASE_SECONDS}},session=session)
        if result.matched_count!=1:raise ControlChangeError('Control transaction lease is no longer owned.')

    def _transaction(self,action):
        try:
            with pymongo.timeout(30),self.database.client.start_session() as session:
                with session.start_transaction(read_concern=ReadConcern('snapshot'),write_concern=WriteConcern('majority'),max_commit_time_ms=5000):
                    self._guard(session)
                    return action(session)
        except ControlChangeError:raise
        except Exception:
            raise ControlChangeError('Control transaction was not confirmed; no fallback is permitted.') from None

    def reserve(self,anchor,prepare_sha256,operation_id,owner_id=None):
        reservation={'epoch':anchor['epoch'],'root_sha256':anchor['root_sha256'],
                     'head_sha256':prepare_sha256,'next_sequence':anchor['next_sequence']+1,
                     'operation_id':operation_id,'owner_id':owner_id}
        def action(session):
            result=self.rows.update_one({'_id':ANCHOR,'phase':'ready','epoch':anchor['epoch'],
                'root_sha256':anchor['root_sha256'],'head_sha256':anchor['head_sha256'],
                'next_sequence':anchor['next_sequence']},
                {'$set':{**reservation,'phase':'prepared'}},session=session)
            if result.matched_count!=1:raise ControlChangeError('Control reservation changed.')
            return reservation
        return self._transaction(action)

    def apply(self,reservation,intent,mutate,verify):
        def action(session):
            query={'_id':ANCHOR,**reservation,'phase':'prepared'}
            # Touch the anchor inside the same transaction as the local writes.
            # This conflicts with competing/frozen writers rather than trusting
            # an earlier read of the lease or an in-memory owner token.
            result=self.rows.update_one(query,{'$set':{'phase':'applying'}},session=session)
            if result.matched_count!=1:raise ControlChangeError('Control transaction reservation changed.')
            outcome=mutate(session)
            if not isinstance(outcome,MutationResult) or type(outcome.applied) is not bool:
                raise ControlChangeError('Control mutation outcome rejected.')
            # Verifier must establish either the intended effect or a definite
            # unchanged precondition using this same snapshot/transaction.
            if verify(session,intent,outcome.applied) is not True:
                raise ControlChangeError('Local control result verification failed.')
            result=self.rows.update_one({'_id':ANCHOR,**reservation,'phase':'applying'},
                {'$set':{'phase':'applied' if outcome.applied else 'effect_absent'}},session=session)
            if result.matched_count!=1:raise ControlChangeError('Control outcome anchor changed.')
            return outcome
        return self._transaction(action)

    def complete(self,reservation,ending_sha256,kind):
        if kind not in ('commit','abort'):raise ControlChangeError('Control completion kind rejected.')
        def action(session):
            result=self.rows.update_one({'_id':ANCHOR,**reservation,
                'phase':'applied' if kind=='commit' else 'effect_absent'},
                {'$set':{'phase':'ready','head_sha256':ending_sha256,'next_sequence':reservation['next_sequence']+1},
                 '$unset':{'operation_id':'','owner_id':''}},session=session)
            if result.matched_count!=1:raise ControlChangeError('Control completion anchor changed.')
        self._transaction(action)

    def confirm_reconciliation(self,reservation,intent,phase,verify):
        """Prove source state and retain the exact anchor in one fenced txn.

        A prepared anchor means the local transaction did not persist. Only
        unchanged source proof may turn it into a definite no-effect outcome.
        No business callback is invoked, and ambiguous commits remain blocked.
        """
        if phase not in ('prepared','applied','effect_absent'):
            raise ControlChangeError('Control reconciliation phase rejected.')
        def action(session):
            result=self.rows.update_one({'_id':ANCHOR,**reservation,'phase':phase},
                {'$set':{'phase':phase}},session=session)
            if result.matched_count!=1:raise ControlChangeError('Control reconciliation reservation changed.')
            if verify(session,intent,phase=='applied') is not True:
                raise ControlChangeError('Control reconciliation source state was not proven.')
            if phase=='prepared':
                result=self.rows.update_one({'_id':ANCHOR,**reservation,'phase':'prepared'},
                    {'$set':{'phase':'effect_absent'}},session=session)
                if result.matched_count!=1:raise ControlChangeError('Control reconciliation reservation changed.')
        self._transaction(action)

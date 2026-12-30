"""Restart-safe source proof for a validated, independently pinned intent.

No writes, provider calls, session creation or recovery authority. The caller
must run this verifier inside MongoControlFence's lease-guarded transaction.
"""
from copy import deepcopy
import hashlib

from .backup_controls import MARKER_FIELDS,MAX_ROWS,project_user
from .control_change import ControlChangeError

PRIVATE_COLLECTIONS=('decisions','snapshots','import_receipts','import_limits','app_sessions')


class SourceVerifier:
    def __init__(self,database,before_state):
        if (before_state.get('history_integrity_verified') is not True or
                before_state.get('unresolved_intent') is not None):
            raise ControlChangeError('Authenticated control precondition required.')
        self.db=database
        self.users={row['_id']:deepcopy(row) for row in before_state['users']}
        self.markers={row['_id']:deepcopy(row) for row in before_state['deletion_ledger']}

    def _empty(self,owner,session):
        from .role_records import private_records_exist
        return (all(self.db[name].count_documents({'owner_id':owner},limit=1,session=session)==0
                    for name in PRIVATE_COLLECTIONS) and not private_records_exist(self.db,owner,session=session))

    def __call__(self,session,intent,applied):
        if session is None or type(applied) is not bool:return False
        owner=intent['owner_id'];op=intent['operation']
        if self.users.get(owner)!=intent['before']:return False
        row=self.db.users.find_one({'_id':owner},session=session)
        expected=intent['after'] if applied else intent['before']
        if (project_user(row) if row is not None else None)!=expected:return False
        markers={key:deepcopy(value) for key,value in self.markers.items() if value['owner_id']==owner}
        if applied:
            for marker in intent['markers']:markers[marker['_id']]=deepcopy(marker)
        # Compare the whole owner's suppression set, not only the touched key.
        # A hidden extra deletion must not be discarded by reconciliation.
        rows=list(self.db.deletion_ledger.find({'owner_id':owner},dict.fromkeys(MARKER_FIELDS,1),
                                              session=session).limit(MAX_ROWS+1))
        if len(rows)>MAX_ROWS or {r['_id']:r for r in rows}!=markers:return False
        if op=='create_user':
            if not applied:return row is None and self._empty(owner,session)
            issuer=row.get('issuer');subject=row.get('subject')
            return (isinstance(issuer,str) and bool(issuer) and isinstance(subject,str) and bool(subject) and
                    owner=='user_'+hashlib.sha256((issuer+'\0'+subject).encode()).hexdigest())
        if op=='workspace_delete':
            from .role_records import assert_supported_database
            assert_supported_database(self.db,session=session)
            decision=intent['decision_id'];key=owner+':'+decision
            workspace=self.db.decisions.find_one({'_id':key},session=session)
            if workspace is None or workspace.get('owner_id')!=owner or workspace.get('id')!=decision:return False
            if not applied:
                # Ordinary edits may have advanced the revision. This proves
                # only that the deletion policy was not applied, not that the
                # workspace content is identical to an old in-memory snapshot.
                return workspace.get('deleted') is not True and 'workspace:'+key not in markers
            marker=intent['markers'][0]
            return (workspace.get('deleted') is True and 'state' not in workspace and
                    workspace.get('deleted_at')==marker.get('deleted_at') and
                    self.db.snapshots.count_documents({'owner_id':owner,'decision_id':decision},limit=1,session=session)==0)
        if op in ('request_deletion','cancel_deletion'):
            if not applied:return True
            generation=row.get('lifecycle_version')
            if not isinstance(generation,str) or not generation:return False
            if self.db.app_sessions.count_documents({'owner_id':owner,'lifecycle_version':{'$ne':generation}},
                                                    limit=1,session=session):return False
            if op=='cancel_deletion':
                return (not any(field in row for field in ('delete_after','delete_requested_at','deletion_id')) and
                        isinstance(row.get('deletion_notice'),dict) and row['deletion_notice'].get('status')=='cancelled')
            return True
        if op=='begin_purge':
            return not applied or (not any(field in row for field in ('email','email_verified','deletion_notice')) and
                                   self._empty(owner,session))
        if op=='finish_purge':
            if not self._empty(owner,session):return False
            if not applied:return True  # Keeps provider cleanup pending; never calls it here.
            return (set(row)<= {'_id','state','deleted_at','lifecycle_version'} and
                    row.get('deleted_at')==intent['markers'][0].get('completed_at'))
        return False

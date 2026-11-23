"""Restart source proof, fictional rows and transaction handles only."""
from copy import deepcopy
import hashlib
import unittest
from unittest.mock import MagicMock

from backend.app.control_verify import SourceVerifier,PRIVATE_COLLECTIONS
from backend.app.control_change import ControlChangeError


class SourceVerifierTests(unittest.TestCase):
    def setUp(self):
        self.db=MagicMock();self.session=object();self.user={'_id':'owner','state':'active'}
        self.state={'history_integrity_verified':True,'unresolved_intent':None,'users':[self.user],'deletion_ledger':[]}
        self.db.users.find_one.return_value=deepcopy(self.user)
        self.db.deletion_ledger.find.return_value.limit.return_value=[]
        for name in PRIVATE_COLLECTIONS:self.db[name].count_documents.return_value=0
        self.db.app_sessions.count_documents.return_value=0;self.db.snapshots.count_documents.return_value=0
        self.intent={'owner_id':'owner','operation':'workspace_delete','before':self.user,'after':self.user,
                     'decision_id':'work','markers':[{'_id':'workspace:owner:work','owner_id':'owner','kind':'workspace',
                                                     'decision_id':'work','deleted_at':'2026-11-22T00:00:00Z'}]}

    def verify(self,applied):return SourceVerifier(self.db,self.state)(self.session,self.intent,applied)

    def test_workspace_policy_proof_all_reads_use_same_session(self):
        self.db.decisions.find_one.return_value={'_id':'owner:work','owner_id':'owner','id':'work','revision':99,'state':{}}
        self.assertTrue(self.verify(False))
        self.db.decisions.find_one.assert_called_with({'_id':'owner:work'},session=self.session)
        self.db.deletion_ledger.find.assert_called_once()
        self.assertIs(self.db.deletion_ledger.find.call_args.kwargs['session'],self.session)
        self.db.decisions.find_one.return_value.update(deleted=True,deleted_at='2026-11-22T00:00:00Z')
        self.db.decisions.find_one.return_value.pop('state')
        self.db.deletion_ledger.find.return_value.limit.return_value=deepcopy(self.intent['markers'])
        self.assertTrue(self.verify(True))
        self.db.snapshots.count_documents.return_value=1
        self.assertFalse(self.verify(True))

    def test_conflicting_marker_source_owner_and_missing_session_fail(self):
        self.db.deletion_ledger.find.return_value.limit.return_value=[{'_id':'account:owner','owner_id':'owner'}]
        self.assertFalse(self.verify(False))
        self.db.deletion_ledger.find.return_value.limit.return_value=[]
        self.db.users.find_one.return_value['state']='deleted';self.assertFalse(self.verify(False))
        self.assertFalse(SourceVerifier(self.db,self.state)(None,self.intent,False))
        self.state['unresolved_intent']={}
        with self.assertRaises(ControlChangeError):SourceVerifier(self.db,self.state)

    def test_registration_requires_derived_identity_or_completely_absent_owner(self):
        issuer='https://fictional.invalid/';subject='fictional|one'
        owner='user_'+hashlib.sha256((issuer+'\0'+subject).encode()).hexdigest()
        self.state['users']=[];self.intent.update(owner_id=owner,operation='create_user',before=None,
            after={'_id':owner,'state':'active'},decision_id=None,markers=[])
        self.db.users.find_one.return_value=None;self.assertTrue(self.verify(False))
        self.db['decisions'].count_documents.return_value=1;self.assertFalse(self.verify(False))
        self.db.users.find_one.return_value={**self.intent['after'],'issuer':issuer,'subject':subject}
        self.assertTrue(self.verify(True))
        self.db.users.find_one.return_value['subject']='different';self.assertFalse(self.verify(True))

    def test_request_and_cancel_require_revoked_old_generation_sessions(self):
        pending={'_id':'owner','state':'pending_deletion','delete_after':100,'delete_requested_at':1,
                 'deletion_id':'fictional','subject':'fictional|one'}
        self.intent.update(operation='request_deletion',after=pending,decision_id=None,markers=[])
        self.db.users.find_one.return_value={**pending,'lifecycle_version':'new'}
        self.assertTrue(self.verify(True));self.db.app_sessions.count_documents.return_value=1
        self.assertFalse(self.verify(True));self.db.app_sessions.count_documents.return_value=0
        self.state['users']=[pending]
        self.intent.update(operation='cancel_deletion',before=pending,after={'_id':'owner','state':'active','restored_at':10})
        self.db.users.find_one.return_value={**self.intent['after'],'lifecycle_version':'new','deletion_notice':{'status':'cancelled'}}
        self.assertTrue(self.verify(True))
        self.db.users.find_one.return_value['deletion_notice']['status']='queued';self.assertFalse(self.verify(True))

    def test_purge_requires_no_remaining_private_data_and_exact_completion_marker(self):
        pending={'_id':'owner','state':'pending_deletion','subject':'fixture','deletion_id':'x','delete_after':2,'delete_requested_at':1}
        purging={**pending,'state':'purging'};marker={'_id':'account:owner','kind':'account','owner_id':'owner'}
        self.state['users']=[pending];self.intent.update(operation='begin_purge',before=pending,after=purging,markers=[marker])
        self.db.users.find_one.return_value=purging
        self.db.deletion_ledger.find.return_value.limit.return_value=[marker]
        self.assertTrue(self.verify(True))
        self.db['app_sessions'].count_documents.return_value=1;self.assertFalse(self.verify(True))
        self.db['app_sessions'].count_documents.return_value=0
        self.state.update(users=[purging],deletion_ledger=[marker])
        completed={**marker,'completed_at':10}
        self.intent.update(operation='finish_purge',before=purging,after={'_id':'owner','state':'deleted'},markers=[completed])
        self.db.users.find_one.return_value={'_id':'owner','state':'deleted','deleted_at':10,'lifecycle_version':'new'}
        self.db.deletion_ledger.find.return_value.limit.return_value=[completed]
        self.assertTrue(self.verify(True))
        self.db.users.find_one.return_value['subject']='retained';self.assertFalse(self.verify(True))


if __name__=='__main__':unittest.main()

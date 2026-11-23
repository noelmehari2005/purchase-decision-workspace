"""Control checkpoints never turn stale copies into offline restore authority."""
from copy import deepcopy
import io
import unittest
from unittest.mock import MagicMock,patch

from backend.app import backup_controls as controls
from backend.app import backup_archive as archive


class ControlEnvelopeTests(unittest.TestCase):
    def setUp(self):
        self.key=b'k'*32;self.source='fixture-source';self.stamp=1_795_000_000
        self.users=[{'_id':'fictional-owner','state':'active'}]
        self.markers=[]

    def seal(self):return controls.seal_controls(self.users,self.markers,self.key,self.source,clock=self.stamp)
    def open(self,blob,**kwargs):
        return controls.open_controls(blob,self.key,self.source,clock=kwargs.get('clock',self.stamp))

    def test_authenticated_roundtrip_uses_fresh_nonce_and_is_confidential(self):
        first=self.seal();second=self.seal()
        self.assertNotEqual(first,second);self.assertNotIn(b'fictional-owner',first)
        self.assertEqual(self.open(first)['users'],self.users)
        self.assertEqual(self.open(first)['deletion_ledger'],[])

    def test_wrong_key_source_tampering_and_archive_purpose_are_rejected(self):
        blob=self.seal()
        invalid=(blob[:-1]+bytes([blob[-1]^1]),b'garbage',
                 archive.seal({n:[] for n in archive.COLLECTIONS},self.key,self.source,clock=self.stamp))
        for value in invalid:
            with self.subTest(value=value[:12]),self.assertRaises(archive.BackupError):self.open(value)
        for key,source in ((b'x'*32,self.source),(self.key,'other-source')):
            with self.assertRaises(archive.BackupError):controls.open_controls(blob,key,source,clock=self.stamp)
        with self.assertRaises(archive.BackupError):archive.open_archive(blob,self.key,clock=self.stamp)

    def test_freshness_boundary_preserves_original_capture_time(self):
        blob=self.seal()
        result=controls.fresh_controls(blob,self.key,self.source,clock=self.stamp+300)
        self.assertEqual(result['captured_at'],self.stamp)
        for stamp in (self.stamp-1,self.stamp+300.001):
            with self.assertRaises(archive.BackupError):controls.fresh_controls(blob,self.key,self.source,clock=stamp)
        # Still decryptable for inspection, but cannot pass the fresh-control gate.
        self.assertEqual(self.open(blob,clock=self.stamp+301)['captured_at'],self.stamp)

    def test_expiry_and_future_capture_are_rejected_at_exact_boundaries(self):
        blob=self.seal()
        for stamp in (self.stamp-31,self.stamp+controls.RETENTION_SECONDS):
            with self.assertRaises(archive.BackupError):self.open(blob,clock=stamp)

    def test_user_projection_excludes_email_sessions_and_active_provider_identity(self):
        private={**self.users[0],'email':'PRIVATE@example.invalid','subject':'PRIVATE-SUBJECT',
                 'issuer':'PRIVATE-ISSUER','lifecycle_version':'OLD-SESSION','deletion_notice':{'status':'queued'}}
        self.assertEqual(controls.project_user(private),self.users[0])
        with self.assertRaises(archive.BackupError):controls.seal_controls([private],[],self.key,self.source,clock=self.stamp)

    def test_pending_and_purging_keep_deadlines_and_encrypted_provider_retry_identity(self):
        for state in ('pending_deletion','purging'):
            row={'_id':'owner','state':state,'delete_requested_at':self.stamp-100,
                 'delete_after':self.stamp+100,'deletion_id':'deletion','subject':'auth0|fictional'}
            projected=controls.project_user({**row,'email':'omit@example.invalid','purge_lease':'omit'})
            self.assertEqual(projected,row)
            blob=controls.seal_controls([row],[],self.key,self.source,clock=self.stamp)
            self.assertEqual(self.open(blob)['users'],[row]);self.assertNotIn(b'auth0|fictional',blob)
            for field in ('subject','delete_after','deletion_id'):
                malformed={k:v for k,v in row.items() if k!=field}
                with self.assertRaises(archive.BackupError):controls.seal_controls([malformed],[],self.key,self.source,clock=self.stamp)

    def test_invalid_fields_duplicate_ids_and_nonfinite_cutoffs_fail_closed(self):
        cases=[([self.users[0],self.users[0]],[]),([{'_id':'owner','state':'unknown'}],[]),
               ([{**self.users[0],'restored_at':float('nan')}],[]),
               (self.users,[{'_id':'account:owner','kind':'account','owner_id':'other'}]),
               (self.users,[{'_id':'account:owner','kind':'account','owner_id':'owner','email':'private'}]),
               (self.users,[{'_id':'workspace:owner:work','kind':'workspace','owner_id':'owner',
                             'decision_id':'work','deleted_at':'not-a-date'}])]
        for users,markers in cases:
            with self.subTest(users=users,markers=markers),self.assertRaises(archive.BackupError):
                controls.seal_controls(users,markers,self.key,self.source,clock=self.stamp)

    def test_newer_workspace_deletion_suppresses_old_archive_without_source_changes(self):
        rows={n:[] for n in archive.COLLECTIONS};rows['users']=deepcopy(self.users)
        rows['decisions']=[{'_id':'fictional-owner:work','owner_id':'fictional-owner','id':'work',
                            'state':archive.sample_workspace(),'revision':1}]
        payload=archive.open_archive(archive.seal(rows,self.key,self.source,clock=self.stamp),self.key,clock=self.stamp)
        before=deepcopy(payload)
        self.markers=[{'_id':'workspace:fictional-owner:work','kind':'workspace','owner_id':'fictional-owner',
                       'decision_id':'work','deleted_at':'2026-11-01T00:00:00Z'}]
        fresh=controls.fresh_controls(self.seal(),self.key,self.source,clock=self.stamp)
        plan=archive.restore_plan(payload,fresh,clock=self.stamp)
        self.assertTrue(plan['decisions'][0]['deleted']);self.assertNotIn('state',plan['decisions'][0])
        self.assertEqual(payload,before)
        with self.assertRaises(archive.BackupError):archive.restore_plan(payload,fresh,clock=self.stamp+301)

    def test_byte_and_row_bounds_are_enforced(self):
        with patch.object(controls,'MAX_BYTES',30),self.assertRaises(archive.BackupError):self.seal()
        with patch.object(controls,'MAX_ROWS',0),self.assertRaises(archive.BackupError):self.seal()


class ControlCaptureTests(unittest.TestCase):
    def setUp(self):
        self.key=b'k'*32;self.source='fixture-source';self.stamp=1_795_000_000
        self.database=MagicMock();self.db=self.database.with_options.return_value
        self.rows={'users':[{'_id':'owner','state':'active','email':'PRIVATE'}],
                   'deletion_ledger':[],
                   'decisions':[{'_id':'owner:deleted','owner_id':'owner','id':'deleted','deleted_at':'2026-11-01T00:00:00Z'}]}
        self.collections={n:MagicMock() for n in self.rows};self.db.__getitem__.side_effect=self.collections.__getitem__
        self.cursors={}
        for name in self.rows:
            cursor=MagicMock();cursor.__enter__.return_value=cursor
            cursor.__iter__.side_effect=lambda name=name:iter(self.rows[name]);self.cursors[name]=cursor
            self.collections[name].find.return_value.batch_size.return_value.max_time_ms.return_value=cursor

    def capture(self):return controls.capture_controls(self.database,self.key,self.source,clock=self.stamp)
    def open(self,blob):return controls.open_controls(blob,self.key,self.source,clock=self.stamp)

    def test_one_snapshot_and_projected_reads_capture_tombstone_before_ledger_cleanup(self):
        before=deepcopy(self.rows);payload=self.open(self.capture())
        self.assertEqual(payload['users'],[{'_id':'owner','state':'active'}])
        self.assertEqual(payload['deletion_ledger'][0]['_id'],'workspace:owner:deleted')
        self.database.client.start_session.assert_called_once_with(snapshot=True)
        session=self.database.client.start_session.return_value.__enter__.return_value
        for name,collection in self.collections.items():
            args,kwargs=collection.find.call_args;self.assertEqual(kwargs['session'],session)
            self.assertEqual(args[0],{'deleted':True} if name=='decisions' else {})
            self.assertIsInstance(args[1],dict)
            if name=='decisions':self.assertNotIn('state',args[1])
        self.assertEqual(self.rows,before)
        self.assertFalse(any(any(word in str(call) for word in ('insert','update','delete_many','drop')) for call in self.database.mock_calls))

    def test_existing_ledger_cutoffs_are_not_replaced_by_tombstone(self):
        row={'_id':'workspace:owner:deleted','kind':'workspace','owner_id':'owner','decision_id':'deleted',
             'deleted_at':'2026-10-01T00:00:00Z','active_purged_at':self.stamp-10,'backup_removal_due':self.stamp+50}
        self.rows['deletion_ledger']=[row]
        self.assertEqual(self.open(self.capture())['deletion_ledger'],[row])

    def test_partial_snapshot_failure_never_returns_checkpoint_or_falls_back(self):
        self.cursors['deletion_ledger'].__iter__.side_effect=RuntimeError('PRIVATE URI password')
        with self.assertRaises(archive.BackupError) as error:self.capture()
        self.assertNotIn('PRIVATE',str(error.exception));self.collections['decisions'].find.assert_not_called()
        self.database.client.start_session.assert_called_once_with(snapshot=True)

    def test_invalid_config_and_oversized_capture_fail_before_success(self):
        with self.assertRaises(archive.BackupError):controls.capture_controls(self.database,b'short',self.source)
        self.database.with_options.assert_not_called()
        with patch.object(controls,'MAX_ROWS',0),self.assertRaises(archive.BackupError):self.capture()

    def test_bad_workspace_identity_is_rejected(self):
        self.rows['decisions'][0]['_id']='unrelated:deleted'
        with self.assertRaises(archive.BackupError):self.capture()


class ControlCliTests(unittest.TestCase):
    def test_cli_success_prints_only_counts_and_no_durability_claim(self):
        from backend.app import backup_staging
        output=io.StringIO();key=bytes.fromhex('ab'*32)
        blob=controls.seal_controls([{'_id':'PRIVATE OWNER','state':'active'}],[],key,backup_staging.SOURCE)
        with patch('sys.argv',['controls','--check-capture']),patch('sys.stdin.isatty',return_value=True),\
                patch('builtins.input',return_value='CHECK CONTROL CAPTURE'),\
                patch('getpass.getpass',side_effect=['ab'*32,'PRIVATE PASSWORD']),\
                patch.object(backup_staging,'read_staging',return_value=blob),patch('sys.stdout',output):
            self.assertEqual(controls.main(),0)
        import json
        result=json.loads(output.getvalue().splitlines()[-1])
        self.assertEqual(result['control_users'],1)
        self.assertFalse(result['uploaded']);self.assertFalse(result['durable_controls_verified'])
        self.assertFalse(result['offline_restore_authorized']);self.assertNotIn('PRIVATE',output.getvalue())

    def test_cli_failure_hides_password_and_private_exception(self):
        from backend.app import backup_staging
        output=io.StringIO()
        with patch('sys.argv',['controls','--check-capture']),patch('sys.stdin.isatty',return_value=True),\
                patch('builtins.input',return_value='CHECK CONTROL CAPTURE'),\
                patch('getpass.getpass',side_effect=['ab'*32,'PRIVATE PASSWORD']),\
                patch.object(backup_staging,'read_staging',side_effect=RuntimeError('PRIVATE URI')),patch('sys.stdout',output):
            self.assertEqual(controls.main(),1)
        self.assertNotIn('PRIVATE',output.getvalue());self.assertIn('No writes or uploads',output.getvalue())

    def test_cli_cancel_and_noninteractive_do_not_request_credentials(self):
        for interactive in (True,False):
            with patch('sys.argv',['controls','--check-capture']),patch('sys.stdin.isatty',return_value=interactive),\
                    patch('builtins.input',return_value='cancel'),patch('getpass.getpass') as secret,patch('sys.stdout',io.StringIO()):
                self.assertEqual(controls.main(),1)
            secret.assert_not_called()


if __name__=='__main__':unittest.main()

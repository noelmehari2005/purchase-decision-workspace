"""Off-site quarantine bridge with fictional ciphertext, no network or Atlas."""
from copy import deepcopy
import hashlib
import io
import time
import unittest
from unittest.mock import MagicMock, Mock, patch

from backend.app import backup_archive as archive, backup_controls as controls
from backend.app import control_journal as journal, control_recovery as recovery
from backend.app.backup_staging import SOURCE
from backend.app.control_registry import initial_pointer
from backend.tests.test_backup_archive import sample


class OffsiteRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.stamp = time.time()
        self.archive_key = 'ab' * 32; self.control_key = 'cd' * 32
        self.blob = archive.seal(sample(), bytes.fromhex(self.archive_key), SOURCE, clock=self.stamp)
        users = [{'_id': row['_id'], 'state': 'active'} for row in sample()['users']]
        checkpoint = controls.seal_controls(users, [], bytes.fromhex(self.control_key), SOURCE, clock=self.stamp)
        self.log = [journal.baseline(checkpoint, bytes.fromhex(self.control_key), SOURCE, clock=self.stamp)]
        self.root = journal.fingerprint(self.log[0])
        self.epoch = journal.open_record(self.log[0], bytes.fromhex(self.control_key), SOURCE)['epoch']
        before = users[0]
        intent = {'operation_id': 'e' * 32, 'operation': 'workspace_delete', 'owner_id': 'a',
                  'decision_id': 'gone', 'before': before, 'after': before,
                  'markers': [{'_id': 'workspace:a:gone', 'owner_id': 'a', 'kind': 'workspace',
                               'decision_id': 'gone', 'deleted_at': '2026-11-23T00:00:00Z'}]}
        self.log.append(journal.append(self.log, bytes.fromhex(self.control_key), SOURCE, self.root, 'prepare', intent))
        self.log.append(journal.append(self.log, bytes.fromhex(self.control_key), SOURCE, self.root, 'commit',
                        {'operation_id': intent['operation_id'], 'prepare_sha256': journal.fingerprint(self.log[-1])}))
        self.pointer = initial_pointer(self.epoch, self.root)
        self.registry = Mock(); self.registry.read.return_value = self.pointer
        self.download = Mock(return_value=self.blob)
        self.read = Mock(return_value={'provider_listing_completed': True, 'records': self.log})
        self.args = dict(file_name='archives/' + 'a' * 32 + '.pdwbackup',
            sha256=hashlib.sha256(self.blob).hexdigest(), archive_encryption=self.archive_key,
            archive_reader_id='archive-reader', archive_reader_key='archive-secret',
            origin='https://pdw-staging-control-registry.fictional.workers.dev', secret='ef' * 32,
            epoch=self.epoch, root=self.root, head=journal.fingerprint(self.log[-1]),
            control_encryption=self.control_key, control_reader_id='control-reader', control_reader_key='control-secret')

    def plan(self):
        return recovery.offsite_plan(**self.args, download=self.download,
                                     registry_factory=Mock(return_value=self.registry), read=self.read)

    def test_archive_uses_newer_independent_suppression_without_primary_or_live_authority(self):
        with patch('backend.app.backup_staging.read_staging', side_effect=AssertionError('No primary')) as primary:
            result = self.plan(); primary.assert_not_called()
        deleted = next(r for r in result['plan']['decisions'] if r['id'] == 'gone')
        self.assertTrue(deleted['deleted']); self.assertNotIn('state', deleted)
        self.assertNotIn('gone', [r['decision_id'] for r in result['plan']['snapshots']])
        self.assertEqual(len(result['plan']['deletion_ledger']), 1)
        for k in ('history_completeness_verified', 'offline_restore_authorized', 'primary_database_used', 'live_access_enabled'):
            self.assertFalse(result[k])
        self.registry.publish.assert_not_called()

    def test_wrong_observed_head_incomplete_listing_and_registry_movement_fail_closed(self):
        self.args['head'] = 'f' * 64
        with self.assertRaises(Exception): self.plan()
        self.args['head'] = journal.fingerprint(self.log[-1])
        self.read.return_value['provider_listing_completed'] = False
        with self.assertRaises(Exception): self.plan()
        self.read.return_value['provider_listing_completed'] = True
        self.registry.read.side_effect = [self.pointer, None]
        with self.assertRaises(Exception): self.plan()

    def test_wrong_checksum_or_decryption_key_never_restores(self):
        self.args['sha256'] = '0' * 64
        with self.assertRaises(Exception): self.plan()
        self.args['sha256'] = hashlib.sha256(self.blob).hexdigest()
        self.args['archive_encryption'] = 'ff' * 32
        with self.assertRaises(Exception): self.plan()

    def client(self):
        factory = MagicMock(); client = factory.return_value.__enter__.return_value
        target = client.__getitem__.return_value
        target.list_collection_names.return_value = []
        target.control_journal_state.count_documents.return_value = 0
        target.restore_manifest.find_one.return_value = {'_id': 'quarantine'}
        return factory, client, target

    def test_remote_or_authorized_target_rejected_before_connecting(self):
        factory, _, _ = self.client(); result = self.plan()
        with self.assertRaises(Exception): recovery.restore_quarantine(result, uri='mongodb+srv://remote', client_factory=factory)
        result['live_access_enabled'] = True
        with self.assertRaises(Exception): recovery.restore_quarantine(result, client_factory=factory)
        factory.assert_not_called()

    def test_existing_target_or_missing_manifest_is_never_dropped(self):
        factory, client, target = self.client(); result = self.plan()
        target.list_collection_names.return_value = ['existing']
        with self.assertRaises(Exception): recovery.restore_quarantine(result, client_factory=factory)
        client.drop_database.assert_not_called()
        target.list_collection_names.side_effect = [[], ['partial']]
        target.restore_manifest.find_one.return_value = None
        with patch.object(recovery, 'restore_test_database', side_effect=RuntimeError('failure')), self.assertRaises(Exception):
            recovery.restore_quarantine(result, client_factory=factory)
        client.drop_database.assert_not_called()

    def test_owned_target_is_removed_on_success_and_verification_failure(self):
        result = self.plan()
        for fail in (False, True):
            factory, client, _ = self.client()
            with patch.object(recovery, 'restore_test_database'), patch.object(recovery, 'verify_local_restore',
                    side_effect=RuntimeError('bad') if fail else None, return_value=2):
                if fail:
                    with self.assertRaises(Exception): recovery.restore_quarantine(result, client_factory=factory)
                else:
                    summary = recovery.restore_quarantine(result, client_factory=factory)
                    self.assertTrue(summary['disposable_target_removed'])
                    self.assertFalse(summary['provider_writes_requested'])
            self.assertRegex(client.drop_database.call_args.args[0], '^pdw_restore_test_[a-f0-9]{32}$')

    def test_cli_cancellation_and_private_failure(self):
        argv = ['drill', '--file', self.args['file_name'], '--sha256', self.args['sha256'],
                '--origin', self.args['origin'], '--epoch', self.epoch, '--root', self.root, '--head', self.args['head']]
        for confirm in ('no', 'RESTORE OFFSITE QUARANTINE'):
            output = io.StringIO()
            with patch('sys.argv', argv), patch('sys.stdin.isatty', return_value=True), \
                    patch('builtins.input', return_value=confirm), patch('getpass.getpass', return_value='PRIVATE'), \
                    patch.object(recovery, 'offsite_plan', side_effect=RuntimeError('PRIVATE')), patch('sys.stdout', output):
                self.assertEqual(recovery.main(), 1)
            self.assertNotIn('PRIVATE', output.getvalue())


if __name__ == '__main__': unittest.main()

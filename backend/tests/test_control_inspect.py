"""Inspection contract with fictional ciphertext and no provider/database calls."""
from copy import deepcopy
import io
import time
import unittest
from unittest.mock import Mock, patch

from backend.app import control_inspect as inspector
from backend.app import control_journal as journal
from backend.app.backup_controls import seal_controls
from backend.app.backup_staging import SOURCE
from backend.app.control_registry import initial_pointer, next_pointer


class InspectionTests(unittest.TestCase):
    def setUp(self):
        self.key = 'ab' * 32
        raw_key = bytes.fromhex(self.key)
        stamp = time.time()
        checkpoint = seal_controls([{'_id': 'fictional-owner', 'state': 'active'}], [], raw_key, SOURCE, clock=stamp)
        self.blob = journal.baseline(checkpoint, raw_key, SOURCE, clock=stamp)
        self.epoch = journal.open_record(self.blob, raw_key, SOURCE)['epoch']
        self.root = journal.fingerprint(self.blob)
        self.pointer = initial_pointer(self.epoch, self.root)
        self.client = Mock()
        self.client.read.return_value = deepcopy(self.pointer)
        self.factory = Mock(return_value=self.client)
        self.read = Mock(return_value={'provider_listing_completed': True, 'records': [self.blob]})

    def inspect(self):
        return inspector.inspect_current('https://pdw-staging-control-registry.fictional.workers.dev',
            'cd' * 32, self.epoch, self.root, self.key, 'fictional-reader', 'fictional-reader-secret',
            registry_factory=self.factory, read=self.read)

    def test_authenticated_history_reports_only_bounded_metadata_without_authority(self):
        result = self.inspect()
        self.assertTrue(result['history_integrity_verified'])
        self.assertEqual(result['record_count'], 1)
        self.assertFalse(result['writes_requested'])
        self.assertFalse(result['primary_database_used'])
        self.assertFalse(result['history_completeness_verified'])
        self.assertFalse(result['offline_restore_authorized'])
        self.assertNotIn('fictional-owner', str(result))
        self.client.publish.assert_not_called()
        self.assertEqual(self.read.call_args.kwargs, {'max_versions': journal.MAX_RECORDS, 'inspection_seconds': 60})

    def test_missing_or_different_genesis_never_downloads(self):
        for pointer in (None, initial_pointer('f' * 32, 'e' * 64)):
            self.client.read.return_value = pointer
            with self.assertRaises(Exception): self.inspect()
            self.read.assert_not_called()

    def test_committed_deletion_marker_is_counted_and_unresolved_is_not_success(self):
        key = bytes.fromhex(self.key)
        owner = {'_id': 'fictional-owner', 'state': 'active'}
        marker = {'_id': 'workspace:fictional-owner:fixture', 'kind': 'workspace',
                  'owner_id': 'fictional-owner', 'decision_id': 'fixture',
                  'deleted_at': '2026-11-23T00:00:00Z'}
        intent = {'operation_id': 'a' * 32, 'operation': 'workspace_delete',
                  'owner_id': 'fictional-owner', 'decision_id': 'fixture',
                  'before': owner, 'after': owner, 'markers': [marker]}
        prepared = journal.append([self.blob], key, SOURCE, self.root, 'prepare', intent)
        self.read.return_value['records'] = [self.blob, prepared]
        self.assertTrue(self.inspect()['unresolved_intent'])
        committed = journal.append([self.blob, prepared], key, SOURCE, self.root, 'commit',
                                   {'operation_id': intent['operation_id'], 'prepare_sha256': journal.fingerprint(prepared)})
        self.read.return_value['records'].append(committed)
        result = self.inspect()
        self.assertFalse(result['unresolved_intent'])
        self.assertEqual(result['suppression_markers'], 1)
        self.assertEqual(result['record_count'], 3)
        self.assertEqual(result['head_sha256'], journal.fingerprint(committed))

    def test_registry_change_during_download_does_not_report_success(self):
        self.client.read.side_effect = [self.pointer, next_pointer(self.pointer, 'e' * 32, 'f' * 64, self.root, 1)]
        with self.assertRaises(Exception): self.inspect()

    def test_incomplete_listing_and_tampered_ciphertext_fail_closed(self):
        for loaded in ({'provider_listing_completed': False, 'records': [self.blob]},
                       {'provider_listing_completed': True, 'records': [self.blob[:-1] + bytes([self.blob[-1] ^ 1])]}):
            self.read.return_value = loaded
            with self.assertRaises(Exception): self.inspect()

    def test_cli_cancellation_and_failure_do_not_print_private_details(self):
        argv = ['inspect', '--origin', 'https://example.invalid', '--epoch', self.epoch, '--root-sha256', self.root]
        for confirmation in ('no', 'INSPECT STAGING JOURNAL'):
            output = io.StringIO()
            with patch('sys.argv', argv), patch('sys.stdin.isatty', return_value=True), \
                    patch('builtins.input', return_value=confirmation), \
                    patch('getpass.getpass', return_value='PRIVATE'), \
                    patch.object(inspector, 'inspect_current', side_effect=RuntimeError('PRIVATE secret')), \
                    patch('sys.stdout', output):
                self.assertEqual(inspector.main(), 1)
            self.assertNotIn('PRIVATE', output.getvalue())


if __name__ == '__main__': unittest.main()

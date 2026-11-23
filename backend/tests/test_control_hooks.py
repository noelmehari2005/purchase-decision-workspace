"""Runtime/anchor policy tests; no credentials or external services."""
import unittest
from unittest.mock import MagicMock,patch

from backend.app.control_hooks import configured_controls,assert_session_policy,JournaledControls
from backend.app.backup_staging import DATABASE
from backend.app.workspaces import StorageError


class ConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.db=MagicMock();self.db.name=DATABASE
        self.anchor={'epoch':'a'*32,'root_sha256':'b'*64,'phase':'ready','head_sha256':'b'*64,'next_sequence':1}
        self.db.control_journal_state.find_one.return_value=self.anchor
        self.env={'PDW_RUNTIME':'staging','PDW_CONTROL_JOURNAL_ENABLED':'1','PDW_CONTROL_ENCRYPTION_KEY':'ab'*32,
            'PDW_CONTROL_EPOCH':'a'*32,'PDW_CONTROL_ROOT_SHA256':'b'*64,
            'PDW_CONTROL_WRITER_KEY_ID':'fictional-writer-id','PDW_CONTROL_WRITER_APPLICATION_KEY':'fictional-writer-key',
            'PDW_CONTROL_READER_KEY_ID':'fictional-reader-id','PDW_CONTROL_READER_APPLICATION_KEY':'fictional-reader-key'}

    def test_disabled_without_anchor_returns_no_service_and_does_not_request_provider(self):
        self.db.control_journal_state.find_one.return_value=None
        with patch('backend.app.control_storage.authorize') as auth:
            self.assertIsNone(configured_controls(self.db,{}));assert_session_policy(self.db,'owner',{})
        auth.assert_not_called()

    def test_removing_enable_flag_does_not_bypass_an_existing_journal(self):
        for operation in (lambda:configured_controls(self.db,{}),lambda:assert_session_policy(self.db,'owner',{})):
            with self.assertRaises(StorageError) as error:operation()
            self.assertEqual(error.exception.status,503)

    def test_missing_mismatched_malformed_or_local_configuration_fails_closed_without_provider(self):
        changes=({'PDW_CONTROL_JOURNAL_ENABLED':'other'},{'PDW_CONTROL_ENCRYPTION_KEY':'PRIVATE INVALID'},
                 {'PDW_CONTROL_ROOT_SHA256':'f'*64},{'PDW_CONTROL_EPOCH':'f'*32},{'PDW_RUNTIME':'local'},
                 {'PDW_CONTROL_READER_KEY_ID':self.env['PDW_CONTROL_WRITER_KEY_ID']})
        with patch('backend.app.control_storage.authorize') as auth:
            for change in changes:
                with self.subTest(change=change),self.assertRaises(StorageError) as error:
                    configured_controls(self.db,{**self.env,**change})
                self.assertNotIn('PRIVATE',str(error.exception))
            self.db.control_journal_state.find_one.return_value=None
            with self.assertRaises(StorageError):configured_controls(self.db,self.env)
        auth.assert_not_called()

    def test_valid_configuration_builds_a_service_without_activating_or_connecting(self):
        with patch('backend.app.control_storage.authorize') as auth:
            self.assertIsInstance(configured_controls(self.db,self.env),JournaledControls)
        auth.assert_not_called()

    def test_uncertain_change_blocks_only_affected_owner_but_bootstrap_blocks_all_private_access(self):
        assert_session_policy(self.db,'owner',self.env)
        for phase in ('prepared','applying','applied','effect_absent'):
            self.anchor.update(phase=phase,owner_id='owner')
            with self.subTest(phase=phase),self.assertRaises(StorageError):assert_session_policy(self.db,'owner',self.env)
            assert_session_policy(self.db,'other-owner',self.env)
        self.anchor['phase']='frozen'
        with self.assertRaises(StorageError):assert_session_policy(self.db,'other-owner',self.env)
        self.db.control_journal_state.find_one.return_value=None
        with self.assertRaises(StorageError):assert_session_policy(self.db,'owner',self.env)

    def test_automatic_registry_follows_current_epoch_with_fixed_genesis_and_rejects_downgrade(self):
        from backend.app.control_registry import initial_pointer,next_pointer
        genesis=initial_pointer('a'*32,'b'*64);current=next_pointer(genesis,'d'*32,'e'*64,'f'*64,3)
        self.anchor.update(epoch=current['epoch'],root_sha256=current['root_sha256'],head_sha256=current['root_sha256'],registry_pointer=current)
        env={**self.env,'PDW_CONTROL_ROTATION_MODE':'automatic','PDW_CONTROL_AUTOMATION_ENABLED':'1'}
        with patch('backend.app.control_registry.from_environ') as client:
            client.return_value.read.return_value=current
            assert_session_policy(self.db,'owner',env)
            coordinator=configured_controls(self.db,env).coordinator()
            self.assertEqual(coordinator.epoch,current['epoch']);self.assertEqual(coordinator.root,current['root_sha256'])
            client.return_value.read.return_value=genesis
            with self.assertRaises(StorageError):assert_session_policy(self.db,'owner',env)
            with self.assertRaises(StorageError):configured_controls(self.db,env)
            client.return_value.read.return_value=current
            with self.assertRaises(StorageError):assert_session_policy(self.db,'owner',{**env,'PDW_CONTROL_ROTATION_MODE':'manual'})
            with self.assertRaises(StorageError):configured_controls(self.db,{**env,'PDW_CONTROL_ROTATION_MODE':'manual'})

    def test_known_automatic_handover_keeps_reads_but_unknown_publication_blocks_them(self):
        from backend.app.control_registry import initial_pointer,next_pointer
        initial=initial_pointer('a'*32,'b'*64);candidate=next_pointer(initial,'d'*32,'e'*64,'b'*64,1)
        self.anchor.update(phase='auto_rotating',registry_pointer=initial,auto_rotation={'pointer':candidate})
        env={**self.env,'PDW_CONTROL_ROTATION_MODE':'automatic','PDW_CONTROL_AUTOMATION_ENABLED':'1'}
        with patch('backend.app.control_registry.from_environ') as client:
            for published in (initial,candidate):
                client.return_value.read.return_value=published
                assert_session_policy(self.db,'owner',env)
            client.return_value.read.return_value=next_pointer(initial,'f'*32,'e'*64,'b'*64,1)
            with self.assertRaises(StorageError):assert_session_policy(self.db,'owner',env)
            client.return_value.read.return_value=candidate
            self.anchor['phase']='auto_initializing'
            with self.assertRaises(StorageError):assert_session_policy(self.db,'owner',env)


if __name__=='__main__':unittest.main()

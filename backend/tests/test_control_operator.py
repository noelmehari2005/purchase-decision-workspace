"""Operator target/role/privacy gates, no network or real credentials."""
import io
from urllib.parse import unquote,urlsplit
import unittest
from unittest.mock import MagicMock,patch

from backend.app import control_operator as operator
from backend.app.control_change import ControlChangeError


class OperatorTests(unittest.TestCase):
    def setUp(self):
        self.factory=MagicMock();self.client=self.factory.return_value.__enter__.return_value
        self.auth={'authenticatedUsers':[{'user':operator.APP_USER,'db':'admin'}],
                   'authenticatedUserRoles':[{'role':'readWrite','db':operator.DATABASE}]}
        self.client.admin.command.return_value={'authInfo':self.auth}
        self.env={'PDW_CONTROL_JOURNAL_ENABLED':'1'}

    def test_fixed_target_role_and_one_reconciliation_without_retry(self):
        with patch.object(operator,'configured_controls') as configure:
            configure.return_value.reconcile.return_value={'reconciled':True,'outcome':'abort','offline_restore_authorized':False}
            self.assertTrue(operator.reconcile_staging('fictional:@password',self.env,client_factory=self.factory)['reconciled'])
            configure.assert_called_once_with(self.client[operator.DATABASE],self.env)
            configure.return_value.reconcile.assert_called_once_with()
        uri=self.factory.call_args.args[0]
        self.assertEqual(urlsplit(uri).hostname,operator.HOST)
        self.assertEqual(unquote(urlsplit(uri).password),'fictional:@password')
        self.assertTrue(self.factory.call_args.kwargs['tls'])

    def test_wrong_role_user_or_extra_privilege_never_reconciles(self):
        for key,value in (('authenticatedUsers',[{'user':'other','db':'admin'}]),
                          ('authenticatedUserRoles',[{'role':'read','db':operator.DATABASE}]),
                          ('authenticatedUserRoles',[{'role':'readWriteAnyDatabase','db':'admin'}])):
            original=self.auth[key];self.auth[key]=value
            with patch.object(operator,'configured_controls') as configure:
                with self.assertRaises(ControlChangeError):operator.reconcile_staging('fictional',self.env,client_factory=self.factory)
                configure.assert_not_called()
            self.auth[key]=original

    def test_disabled_configuration_and_private_failure(self):
        with self.assertRaises(ControlChangeError):operator.reconcile_staging('fictional',{},client_factory=self.factory)
        self.factory.assert_not_called()
        self.factory.side_effect=RuntimeError('PRIVATE URI password')
        with self.assertRaises(ControlChangeError) as error:operator.reconcile_staging('fictional',self.env,client_factory=self.factory)
        self.assertNotIn('PRIVATE',str(error.exception))

    def test_cli_cancellation_never_requests_credentials_or_connects(self):
        argv=['operator','--reconcile','--epoch','a'*32,'--root-sha256','b'*64]
        with patch('sys.argv',argv),patch('sys.stdin.isatty',return_value=True),\
                patch('builtins.input',return_value='no'),patch('getpass.getpass') as secret,\
                patch.object(operator,'reconcile_staging') as run,patch('sys.stdout',io.StringIO()):
            self.assertEqual(operator.main(),1)
        secret.assert_not_called();run.assert_not_called()

    def test_rotation_dispatch_reuses_exact_role_check_and_requires_confirmation(self):
        from backend.app.control_bootstrap import STOPPED_CONFIRMATION
        with self.assertRaises(ControlChangeError):
            operator.rotate_staging('fictional',self.env,'prepare','yes',client_factory=self.factory)
        self.factory.assert_not_called()
        with patch.object(operator,'configured_controls') as configure,\
                patch('backend.app.control_rotation.ControlRotation') as rotation:
            c=configure.return_value.coordinator.return_value
            c.key=b'k'*32;c.source='fictional';c.epoch='a'*32;c.root='b'*64
            rotation.return_value.prepare.return_value={'baseline_verified':False}
            self.assertEqual(operator.rotate_staging('fictional',self.env,'prepare',STOPPED_CONFIRMATION,
                client_factory=self.factory),{'baseline_verified':False})
            rotation.return_value.prepare.assert_called_once_with(STOPPED_CONFIRMATION)
            configure.assert_called_once_with(self.client[operator.DATABASE],self.env)
        with self.assertRaises(ControlChangeError):
            operator.rotate_staging('fictional',self.env,'switch',STOPPED_CONFIRMATION,client_factory=self.factory)

    def test_cli_rotation_invalid_switch_pins_never_request_credentials(self):
        argv=['operator','--rotation-switch','--epoch','a'*32,'--root-sha256','b'*64]
        with patch('sys.argv',argv),patch('sys.stdin.isatty',return_value=True),\
                patch('getpass.getpass') as secret,patch.object(operator,'rotate_staging') as run,\
                patch('sys.stdout',io.StringIO()):
            self.assertEqual(operator.main(),1)
        secret.assert_not_called();run.assert_not_called()

    def test_initial_prepare_uses_fixed_role_and_rejects_shared_or_malformed_credentials(self):
        from backend.app.control_bootstrap import STOPPED_CONFIRMATION
        env={**self.env,'PDW_RUNTIME':'staging','PDW_CONTROL_ENCRYPTION_KEY':'ab'*32,
             'PDW_CONTROL_WRITER_KEY_ID':'fictional-writer','PDW_CONTROL_WRITER_APPLICATION_KEY':'writer-secret',
             'PDW_CONTROL_READER_KEY_ID':'fictional-reader','PDW_CONTROL_READER_APPLICATION_KEY':'reader-secret'}
        with patch.object(operator,'configured_controls') as configure,\
                patch('backend.app.control_bootstrap.ControlBootstrap') as setup:
            setup.return_value.prepare.return_value={'baseline_verified':False}
            self.assertEqual(operator.bootstrap_staging('fictional',env,'prepare',STOPPED_CONFIRMATION,
                client_factory=self.factory),{'baseline_verified':False})
            configure.assert_not_called();setup.return_value.prepare.assert_called_once_with(STOPPED_CONFIRMATION)
        self.factory.reset_mock()
        bad={**env,'PDW_CONTROL_READER_KEY_ID':env['PDW_CONTROL_WRITER_KEY_ID']}
        with self.assertRaises(ControlChangeError):operator.bootstrap_staging('fictional',bad,'prepare',STOPPED_CONFIRMATION,
            client_factory=self.factory)
        self.factory.assert_not_called()
        self.auth['authenticatedUserRoles']=[{'role':'readWriteAnyDatabase','db':'admin'}]
        with patch('backend.app.control_bootstrap.ControlBootstrap') as setup:
            with self.assertRaises(ControlChangeError):operator.bootstrap_staging('fictional',env,'prepare',STOPPED_CONFIRMATION,
                client_factory=self.factory)
            setup.assert_not_called()

    def test_cli_initial_prepare_without_pins_can_cancel_without_secret_or_request(self):
        with patch('sys.argv',['operator','--bootstrap-prepare']),patch('sys.stdin.isatty',return_value=True),\
                patch('builtins.input',return_value='no'),patch('getpass.getpass') as secret,\
                patch.object(operator,'bootstrap_staging') as run,patch('sys.stdout',io.StringIO()):
            self.assertEqual(operator.main(),1)
        secret.assert_not_called();run.assert_not_called()

    def test_cli_automatic_mode_requires_registry_configuration_before_secret_or_network(self):
        for extra in ([],['--registry-origin','https://example.com']):
            with patch('sys.argv',['operator','--bootstrap-prepare','--automatic',*extra]),\
                    patch('sys.stdin.isatty',return_value=True),patch('getpass.getpass') as secret,\
                    patch.object(operator,'bootstrap_staging') as run,patch('sys.stdout',io.StringIO()):
                self.assertEqual(operator.main(),1)
            secret.assert_not_called();run.assert_not_called()

    def test_registered_initial_activation_dispatches_to_automatic_protocol(self):
        from backend.app.control_bootstrap import STOPPED_CONFIRMATION
        env={**self.env,'PDW_RUNTIME':'staging','PDW_CONTROL_ENCRYPTION_KEY':'ab'*32,
             'PDW_CONTROL_WRITER_KEY_ID':'writer-id','PDW_CONTROL_WRITER_APPLICATION_KEY':'writer-secret',
             'PDW_CONTROL_READER_KEY_ID':'reader-id','PDW_CONTROL_READER_APPLICATION_KEY':'reader-secret',
             'PDW_CONTROL_ROTATION_MODE':'automatic','PDW_CONTROL_AUTOMATION_ENABLED':'1',
             'PDW_CONTROL_REGISTRY_ORIGIN':'https://pdw-staging-control-registry.fictional.workers.dev',
             'PDW_CONTROL_REGISTRY_SECRET':'cd'*32,'PDW_CONTROL_EPOCH':'a'*32,'PDW_CONTROL_ROOT_SHA256':'b'*64}
        self.client[operator.DATABASE].control_journal_state.find_one.return_value={'epoch':'a'*32,'root_sha256':'b'*64}
        with patch('backend.app.control_auto.AutomaticBootstrap') as setup,patch('backend.app.control_registry.from_environ') as registry:
            setup.return_value.activate_registered.return_value={'journal_ready':True}
            result=operator.bootstrap_staging('fictional',env,'activate',STOPPED_CONFIRMATION,client_factory=self.factory)
            self.assertTrue(result['journal_ready'])
            setup.return_value.activate_registered.assert_called_once_with('a'*32,'b'*64,STOPPED_CONFIRMATION)
            registry.assert_called_once_with(env)


if __name__=='__main__':unittest.main()

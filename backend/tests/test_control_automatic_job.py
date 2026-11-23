"""Scheduler and quota gates; no real credentials, database or provider."""
from datetime import timezone
import unittest
from unittest.mock import MagicMock,patch

from pymongo.errors import DuplicateKeyError

from backend.app import control_automatic_job as job,control_budget as quota,control_registry as registry
from backend.app.backup_staging import DATABASE
from backend.app.control_change import ControlChangeError


class JobTests(unittest.TestCase):
    def setUp(self):
        self.db=MagicMock();self.db.name=DATABASE;self.stamp=1_795_000_000
        self.pointer=registry.initial_pointer('a'*32,'b'*64)
        self.anchor={'epoch':'a'*32,'root_sha256':'b'*64,'head_sha256':'b'*64,'next_sequence':1,
                     'phase':'ready','registry_pointer':self.pointer,'epoch_started_at':self.stamp}
        self.db.control_journal_state.find_one.return_value=self.anchor
        self.db.system_status.find_one.return_value={}
        self.db.control_network_budget.find_one.return_value=None
        self.env={'PDW_RUNTIME':'staging','PDW_CONTROL_JOURNAL_ENABLED':'1','PDW_CONTROL_ROTATION_MODE':'automatic',
            'PDW_CONTROL_AUTOMATION_ENABLED':'1','PDW_CONTROL_ENCRYPTION_KEY':'ab'*32,
            'PDW_CONTROL_WRITER_KEY_ID':'writer-id','PDW_CONTROL_WRITER_APPLICATION_KEY':'writer-key',
            'PDW_CONTROL_READER_KEY_ID':'reader-id','PDW_CONTROL_READER_APPLICATION_KEY':'reader-key'}
        self.keys=MagicMock(return_value={'writer_key_expires_at':self.stamp+30*86400,'reader_key_expires_at':self.stamp+30*86400})
        self.factory=MagicMock();self.factory.return_value.run_automatic.return_value={'status':'ok','rotated':False,'registry_verified':True}
        self.registry=MagicMock()

    def run_job(self):return job.run(self.db,environ=self.env,clock=lambda:self.stamp,
        registry_factory=self.registry,rotation_factory=self.factory,key_check=self.keys)

    def test_disabled_has_no_database_registry_or_rotation_side_effects(self):
        self.assertEqual(job.run(self.db,environ={}),{'status':'disabled'})
        self.db.assert_not_called();self.db.control_journal_state.find_one.assert_not_called()

    def test_key_health_checked_daily_cached_and_expiry_remains_visible(self):
        self.assertEqual(self.run_job()['status'],'ok');self.keys.assert_called_once()
        self.db.system_status.find_one.return_value={**self.keys.return_value,'keys_checked_at':self.stamp}
        self.assertEqual(self.run_job()['status'],'ok');self.keys.assert_called_once()
        self.db.system_status.find_one.return_value['writer_key_expires_at']=self.stamp+13*86400
        result=self.run_job();self.assertEqual(result['status'],'attention');self.assertTrue(result['keys_rotation_due'])
        self.db.system_status.find_one.return_value['writer_key_expires_at']=self.stamp+30*86400
        self.db.control_network_budget.find_one.return_value={'changes':quota.MAX_CHANGES}
        result=self.run_job();self.assertEqual(result['status'],'attention');self.assertTrue(result['budget_attention'])
        self.env['PDW_CONTROL_WRITER_KEY_ID']='replacement-writer'
        self.run_job();self.assertEqual(self.keys.call_count,2)

    def test_invalid_mode_and_failures_cannot_report_healthy_or_leak(self):
        self.env['PDW_CONTROL_ROTATION_MODE']='manual'
        with self.assertRaises(ControlChangeError):self.run_job()
        self.keys.assert_not_called();self.registry.assert_not_called()
        self.env['PDW_CONTROL_ROTATION_MODE']='automatic'
        self.factory.return_value.run_automatic.side_effect=RuntimeError('PRIVATE credentials')
        with self.assertRaises(ControlChangeError) as error:self.run_job()
        self.assertNotIn('PRIVATE',str(error.exception))
        self.assertEqual(self.db.system_status.update_one.call_args.args[1]['$set']['status'],'failed')

    def test_history_download_bound_is_reserved_before_transport(self):
        budget=MagicMock()
        with patch('backend.app.control_storage.read_history',return_value={'records':[]}) as read:
            job.bounded_history(self.db,budget,'a'*32,'b'*64,b'k'*32,'reader','secret')
            budget.inspection.assert_called_once_with(5)
            self.assertEqual(read.call_args.kwargs['max_versions'],5)
            self.assertEqual(read.call_args.kwargs['inspection_seconds'],20)
            budget.inspection.side_effect=ControlChangeError('Budget exhausted.')
            read.reset_mock()
            with self.assertRaises(ControlChangeError):job.bounded_history(self.db,budget,'a'*32,'b'*64,b'k'*32,'reader','secret')
            read.assert_not_called()


class BudgetTests(unittest.TestCase):
    def test_utc_budget_supports_missing_independent_counters_and_expiring_metadata(self):
        db=MagicMock();budget=quota.ControlBudget(db,clock=lambda:1_795_000_000)
        budget.inspection(5);budget.change()
        query,update=db.control_network_budget.find_one_and_update.call_args.args
        self.assertIn('$exists',str(query));self.assertEqual(update['$inc'],{'changes':1})
        self.assertIs(update['$setOnInsert']['expires_at'].tzinfo,timezone.utc)
        self.assertNotIn('owner_id',update['$setOnInsert'])
        db.control_network_budget.find_one_and_update.side_effect=DuplicateKeyError('PRIVATE details')
        with self.assertRaises(ControlChangeError) as error:budget.change()
        self.assertNotIn('PRIVATE',str(error.exception))


if __name__=='__main__':unittest.main()

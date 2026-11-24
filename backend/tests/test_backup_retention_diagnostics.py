"""Read-only scoped lifecycle evidence; provider clock and unavailable fields."""
from datetime import datetime, timezone
from email.utils import format_datetime
import io
import json
import unittest
from unittest.mock import patch

import httpx

from backend.app import backup_retention as retention
from backend.app.backup_storage import BUCKET_ID, BUCKET_NAME, BackupStorageError


class DiagnosticTests(unittest.TestCase):
    def setUp(self):
        self.stamp=datetime(2026,11,24,tzinfo=timezone.utc).timestamp()
        self.calls=[];self.status=200
        self.date=format_datetime(datetime.fromtimestamp(self.stamp,timezone.utc),usegmt=True)
        self.file_date=None
        self.rules=[{'fileNamePrefix':'archives/','daysFromUploadingToHiding':27,'daysFromHidingToDeleting':1},
                    {'fileNamePrefix':retention.PROBE,'daysFromUploadingToHiding':1,'daysFromHidingToDeleting':1}]
        self.bucket={'bucketId':BUCKET_ID,'bucketName':BUCKET_NAME,'lifecycleRules':self.rules,
                     'fileLockConfiguration':{'isClientAuthorizedToRead':False,'value':None}}
        self.files=[{'fileName':retention.PROBE,'action':'upload','uploadTimestamp':int((self.stamp-72*3600)*1000),
                     'fileRetention':{'isClientAuthorizedToRead':False,'value':None},
                     'legalHold':{'isClientAuthorizedToRead':False,'value':None}}]
        self.extra={}

    def handler(self,request):
        self.calls.append(request)
        if len(self.calls)==1:
            self.assertEqual(request.method,'GET')
            return httpx.Response(200,json={'accountId':'fictional-account','authorizationToken':'PRIVATE-TOKEN',
                'apiInfo':{'storageApi':{'apiUrl':'https://api005.backblazeb2.com','allowed':{
                    'buckets':[{'id':BUCKET_ID,'name':BUCKET_NAME}],'namePrefix':'archives/',
                    'capabilities':['listBuckets','listFiles','readFiles']}}}},headers={'Date':self.date})
        self.assertEqual(request.headers['Authorization'],'PRIVATE-TOKEN')
        self.assertEqual(request.method,'POST')
        if request.url.path.endswith('/b2_list_buckets'):
            self.assertEqual(json.loads(request.content),{'accountId':'fictional-account','bucketId':BUCKET_ID})
            return httpx.Response(self.status,json={'buckets':[self.bucket],'PRIVATE':'not emitted'},headers={'Date':self.date})
        self.assertEqual(request.url.path,'/b2api/v4/b2_list_file_versions')
        self.assertEqual(json.loads(request.content),{'bucketId':BUCKET_ID,'prefix':retention.PROBE,'maxFileCount':100})
        date=self.date if self.file_date is None else self.file_date
        return httpx.Response(200,json={'files':self.files,**self.extra},headers={'Date':date} if date else {})

    def factory(self,**kwargs):
        self.assertFalse(kwargs['trust_env']);self.assertFalse(kwargs['follow_redirects'])
        return httpx.Client(transport=httpx.MockTransport(self.handler),**kwargs)

    def run_check(self):
        return retention.diagnose_probe('reader','PRIVATE-secret',client_factory=self.factory,clock=lambda:self.stamp+3600)

    def test_rules_and_age_are_compared_using_provider_time_with_only_three_scoped_reads(self):
        result=self.run_check()
        self.assertEqual(len(self.calls),3)
        self.assertEqual(result['effective_hide_days'],1)
        self.assertEqual(result['effective_delete_days'],1)
        self.assertEqual(result['probe_versions'][0]['age_hours_at_provider'],72)
        self.assertEqual(result['local_minus_provider_seconds'],3600)
        self.assertEqual(result['observation'],'hiding_not_observed_after_daily_window')
        self.assertFalse(result['deletion_requested_by_command']);self.assertFalse(result['rules_changed'])
        self.assertFalse(result['processing_sla_verified']);self.assertFalse(result['real_archive_expiry_verified'])
        self.assertNotIn('PRIVATE',json.dumps(result))

    def test_filtered_retention_and_hold_values_are_unknown_not_off(self):
        result=self.run_check()
        self.assertEqual(result['bucket_object_lock_enabled'],'not_visible_to_reader')
        self.assertEqual(result['probe_versions'][0]['legal_hold'],'not_visible_to_reader')
        self.assertEqual(result['probe_versions'][0]['file_retention_mode'],'not_visible_to_reader')

    def test_visible_lock_fields_are_narrowly_reported(self):
        self.bucket['fileLockConfiguration']={'isClientAuthorizedToRead':True,'value':{'isFileLockEnabled':False,'PRIVATE':'never output'}}
        self.files[0]['fileRetention']={'isClientAuthorizedToRead':True,'value':{'mode':None}}
        self.files[0]['legalHold']={'isClientAuthorizedToRead':True,'value':'off'}
        result=self.run_check()
        self.assertIs(result['bucket_object_lock_enabled'],False)
        self.assertEqual(result['probe_versions'][0]['legal_hold'],'off')
        self.assertIsNone(result['probe_versions'][0]['file_retention_mode'])
        self.assertNotIn('PRIVATE',json.dumps(result))

    def test_missing_provider_date_does_not_substitute_the_local_clock(self):
        self.file_date=''
        result=self.run_check()
        self.assertIsNone(result['provider_time_utc'])
        self.assertIsNone(result['probe_versions'][0]['age_hours_at_provider'])
        self.assertEqual(result['observation'],'timing_unverified')

    def test_nonmatching_prefix_does_not_receive_the_accelerated_rule(self):
        self.rules[1]['fileNamePrefix']=retention.PROBE+'/'
        result=self.run_check()
        self.assertEqual(result['effective_hide_days'],27)
        self.assertEqual(result['observation'],'awaiting_daily_processing')

    def test_absence_and_hidden_versions_are_distinct(self):
        self.files=[]
        result=self.run_check();self.assertTrue(result['probe_expiry_verified'])
        self.assertEqual(result['observation'],'probe_absent')
        self.calls=[];self.files=[{'fileName':retention.PROBE,'action':'hide','uploadTimestamp':str(int(self.stamp*1000))}]
        result=self.run_check();self.assertFalse(result['probe_expiry_verified'])
        self.assertEqual(result['observation'],'hidden_versions_still_present')

    def test_malformed_or_incomplete_metadata_cannot_be_used_as_expiry_evidence(self):
        for change in ('bucket','pagination','timestamp','rule'):
            self.setUp()
            if change=='bucket':self.bucket['bucketId']='wrong'
            if change=='pagination':self.extra['nextFileId']='more'
            if change=='timestamp':self.files[0]['uploadTimestamp']=True
            if change=='rule':self.rules[1]['daysFromUploadingToHiding']=0
            with self.subTest(change=change),self.assertRaises(BackupStorageError):self.run_check()

    def test_denied_bucket_request_fails_without_new_privileges_or_raw_errors(self):
        self.status=403
        with self.assertRaises(BackupStorageError) as error:self.run_check()
        self.assertEqual(len(self.calls),2)
        self.assertNotIn('PRIVATE',str(error.exception))

    def test_cli_diagnosis_uses_hidden_inputs_and_redacts_failures(self):
        output=io.StringIO()
        with patch('sys.argv',['retention','--diagnose-probe']),patch('sys.stdin.isatty',return_value=True),\
                patch('getpass.getpass',return_value='PRIVATE'),patch.object(retention,'diagnose_probe',side_effect=RuntimeError('PRIVATE')),\
                patch('sys.stdout',output):
            self.assertEqual(retention.main(),1)
        self.assertNotIn('PRIVATE',output.getvalue())


if __name__=='__main__':unittest.main()

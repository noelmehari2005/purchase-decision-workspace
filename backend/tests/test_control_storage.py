"""Mocked B2 transport: every historical version must be authenticated."""
import hashlib
import json
import io
import unittest
from unittest.mock import patch

import httpx

from backend.app import control_journal as journal,control_storage as storage,backup_controls as controls
from backend.app.backup_storage import BUCKET_ID,BUCKET_NAME,BackupStorageError


class ControlStorageTests(unittest.TestCase):
    def setUp(self):
        self.stamp=1_795_000_000;self.key=b'k'*32;self.source='fictional-source';self.calls=[]
        checkpoint=controls.seal_controls([{'_id':'owner','state':'active'}],[],self.key,self.source,clock=self.stamp)
        self.blob=journal.baseline(checkpoint,self.key,self.source,clock=self.stamp)
        self.root=journal.fingerprint(self.blob);self.epoch=journal.open_record(self.blob,self.key,self.source,clock=self.stamp)['epoch']
        self.name='controls/'+self.epoch+'/'+self.root+'.pdwcontrol'
        self.kind='reader';self.scope={};self.extra={};self.status=200;self.download=self.blob;self.pages=None;self.objects={}
        self.files=[{'fileId':'fictional-file-id','fileName':self.name,'action':'upload','contentLength':len(self.blob)}]

    def handler(self,request):
        self.calls.append(request)
        if request.url.path.endswith('b2_authorize_account'):
            return httpx.Response(200,json={'authorizationToken':'fictional-token',
                'apiInfo':{'storageApi':{'apiUrl':'https://api005.backblazeb2.com','downloadUrl':'https://f005.backblazeb2.com',
                    'allowed':{'buckets':[{'id':BUCKET_ID,'name':BUCKET_NAME}],'namePrefix':'controls/',
                               'capabilities':sorted(storage.CAPABILITIES[self.kind]),**self.scope}}}})
        if request.url.path.endswith('b2_list_file_versions'):
            body=json.loads(request.content)
            self.assertEqual(body['bucketId'],BUCKET_ID);self.assertEqual(body['prefix'],'controls/'+self.epoch+'/')
            return httpx.Response(self.status,json=self.pages.pop(0) if self.pages else {'files':self.files,**self.extra})
        if request.url.path.endswith('b2_download_file_by_id'):
            self.assertEqual(request.headers['Authorization'],'fictional-token')
            self.assertNotIn('fictional-token',str(request.url))
            return httpx.Response(self.status,content=self.objects.get(request.url.params['fileId'],self.download))
        if request.url.path.endswith('b2_get_upload_url'):
            return httpx.Response(200,json={'bucketId':BUCKET_ID,'uploadUrl':'https://pod-005.backblazeb2.com/b2api/v4/b2_upload_file/token',
                                          'authorizationToken':'fictional-upload-token'})
        self.assertEqual(request.headers['X-Bz-File-Name'],self.name)
        self.assertEqual(request.content,self.blob);self.assertNotIn(b'owner',request.content)
        return httpx.Response(self.status,json={'bucketId':BUCKET_ID,'fileName':self.name,'contentLength':len(self.blob),
                                               'contentSha1':hashlib.sha1(self.blob).hexdigest(),'fileId':'fictional-file-id',**self.extra})

    def factory(self,**kwargs):
        self.assertFalse(kwargs['trust_env']);self.assertFalse(kwargs['follow_redirects'])
        return httpx.Client(transport=httpx.MockTransport(self.handler),**kwargs)

    def read(self):return storage.read_history(self.epoch,self.root,self.key,self.source,'reader-id','reader-secret',client_factory=self.factory,clock=self.stamp)

    def test_reserved_version_bound_rejects_excess_versions_before_any_download(self):
        self.files=[{**self.files[0],'fileId':'duplicate-'+str(n)} for n in range(2)]
        with self.assertRaises(BackupStorageError):
            storage.read_history(self.epoch,self.root,self.key,self.source,'reader-id','reader-secret',
                                 client_factory=self.factory,clock=self.stamp,max_versions=1)
        self.assertFalse(any(call.url.path.endswith('b2_download_file_by_id') for call in self.calls))

    def test_key_health_is_scope_checked_and_missing_expiry_is_not_invented(self):
        from unittest.mock import MagicMock
        factory=MagicMock()
        with patch.object(storage,'authorize',side_effect=[({'applicationKeyExpirationTimestamp':self.stamp*1000},{}),({}, {})]) as auth:
            result=storage.check_keys('writer','writer-key','reader','reader-key',client_factory=factory)
        self.assertEqual(result['writer_key_expires_at'],self.stamp);self.assertIsNone(result['reader_key_expires_at'])
        self.assertEqual([call.args[-1] for call in auth.call_args_list],['writer','reader'])

    def test_streaming_download_checks_absolute_budget_between_chunks(self):
        clock=iter([0,11])
        with httpx.Client(transport=httpx.MockTransport(lambda request:httpx.Response(200,content=b'fictional'))) as client:
            with self.assertRaises(BackupStorageError):storage._download(client,{'downloadUrl':'https://f005.backblazeb2.com'},
                'fictional-token','fictional-file-id',deadline=10,monotonic=lambda:next(clock))
    def upload(self):
        self.kind='writer'
        return storage.upload_record(self.blob,self.key,self.source,'writer-id','writer-secret',client_factory=self.factory,clock=self.stamp)

    def test_upload_is_content_addressed_acknowledged_but_not_offline_authority(self):
        result=self.upload();self.assertTrue(result['upload_acknowledged']);self.assertEqual(result['sha256'],self.root)
        self.assertFalse(result['offline_restore_authorized']);self.assertFalse(result['durable_controls_verified'])
        self.assertEqual(len(self.calls),3)

    def test_complete_read_verifies_root_and_record_without_claiming_latest(self):
        result=self.read();self.assertEqual(result['records'],[self.blob])
        self.assertTrue(result['provider_listing_completed'])
        self.assertFalse(result['state']['history_completeness_verified']);self.assertFalse(result['offline_restore_authorized'])
        self.assertEqual(len(self.calls),3)

    def test_archive_master_wrong_bucket_and_delete_capabilities_are_rejected(self):
        for scope in ({'namePrefix':'archives/'},{'namePrefix':''},{'buckets':None},
                      {'capabilities':['listBuckets','readFiles','listFiles','deleteFiles']}):
            self.scope=scope;self.calls=[]
            with self.subTest(scope=scope),self.assertRaises(BackupStorageError):self.read()
            self.assertEqual(len(self.calls),1)

    def test_empty_hidden_out_of_scope_and_incomplete_listings_never_prove_removal(self):
        baseline=self.files[0]
        for files,extra in (([],{}),([{**baseline,'action':'hide'}],{}),
                            ([{**baseline,'fileName':'archives/other'}],{}),
                            ([baseline],{'nextFileName':'outside-prefix','nextFileId':'next'}),
                            ([baseline],{'nextFileName':None,'nextFileId':'next'})):
            self.files=files;self.extra=extra;self.calls=[]
            with self.subTest(files=files,extra=extra),self.assertRaises(BackupStorageError):self.read()
            self.assertEqual(len(self.calls),2)

    def test_truncated_corrupted_and_oversized_objects_fail_closed(self):
        for value in (self.blob[:-1],self.blob[:-1]+bytes([self.blob[-1]^1]),b'x'*(storage.MAX_BYTES+len(journal.MAGIC)+29)):
            self.download=value;self.calls=[]
            with self.subTest(size=len(value)),self.assertRaises(BackupStorageError):self.read()

    def test_identical_retry_versions_deduplicate_but_duplicate_file_ids_fail(self):
        self.files.append({**self.files[0],'fileId':'second-upload-id'})
        result=self.read();self.assertEqual(result['listed_versions'],2);self.assertEqual(len(result['records']),1)
        self.files[1]['fileId']=self.files[0]['fileId']
        with self.assertRaises(BackupStorageError):self.read()

    def test_errors_and_wrong_upload_acknowledgement_do_not_retry(self):
        for status in (403,404,503):
            self.status=status;self.calls=[]
            with self.subTest(status=status),self.assertRaises(BackupStorageError):self.read()
            self.assertEqual(len(self.calls),2)
        self.status=200
        for extra in ({'contentLength':0},{'contentSha1':'wrong'},{'fileName':'other'},{'fileId':''}):
            self.extra=extra;self.calls=[]
            with self.subTest(extra=extra),self.assertRaises(BackupStorageError):self.upload()
            self.assertEqual(len(self.calls),3)

    def test_invalid_record_never_requests_storage(self):
        with self.assertRaises(BackupStorageError):storage.upload_record(b'bad',self.key,self.source,'id','secret',client_factory=self.factory)
        self.assertEqual(self.calls,[])

    def test_pagination_is_completed_and_hash_sorted_storage_order_does_not_lose_events(self):
        active={'_id':'owner','state':'active'}
        data={'operation_id':'a'*32,'operation':'workspace_delete','owner_id':'owner','decision_id':'work',
              'before':active,'after':active,'markers':[{'_id':'workspace:owner:work','kind':'workspace',
                'owner_id':'owner','decision_id':'work','deleted_at':'2026-11-01T00:00:00Z'}]}
        second=journal.append([self.blob],self.key,self.source,self.root,'prepare',data,clock=self.stamp)
        third=journal.append([self.blob,second],self.key,self.source,self.root,'commit',
            {'operation_id':'a'*32,'prepare_sha256':journal.fingerprint(second)},clock=self.stamp)
        rows=[]
        for index,blob in enumerate((third,self.blob,second)):
            file_id='file-'+str(index);self.objects[file_id]=blob
            rows.append({'fileId':file_id,'fileName':'controls/'+self.epoch+'/'+journal.fingerprint(blob)+'.pdwcontrol',
                         'action':'upload','contentLength':len(blob)})
        self.pages=[{'files':rows[:1],'nextFileName':rows[1]['fileName'],'nextFileId':rows[1]['fileId']},
                    {'files':rows[1:],'nextFileName':None,'nextFileId':None}]
        result=self.read()
        self.assertEqual(result['records'],[self.blob,second,third])
        self.assertEqual(result['state']['deletion_ledger'][0]['_id'],'workspace:owner:work')
        self.assertFalse(result['state']['history_completeness_verified'])

    def test_inspection_deadline_stops_before_additional_requests(self):
        timer=iter((0,0,91))
        with self.assertRaises(BackupStorageError):storage.read_history(self.epoch,self.root,self.key,self.source,'id','secret',
            client_factory=self.factory,clock=self.stamp,monotonic=lambda:next(timer))
        self.assertEqual(len(self.calls),1)

    def test_cli_fixture_failure_never_opens_atlas_or_prints_credentials(self):
        output=io.StringIO()
        with patch('sys.argv',['control_storage','--exercise-fixture']),patch('sys.stdin.isatty',return_value=True),\
                patch('builtins.input',return_value='UPLOAD CONTROL FIXTURE'),\
                patch('getpass.getpass',side_effect=['PRIVATE-ID','PRIVATE-WRITER','PRIVATE-READER-ID','PRIVATE-READER']),\
                patch.object(storage,'upload_record',side_effect=RuntimeError('PRIVATE RESPONSE')),patch('sys.stdout',output):
            self.assertEqual(storage.main(),1)
        self.assertNotIn('PRIVATE',output.getvalue());self.assertIn('not confirmed at upload',output.getvalue())


if __name__=='__main__':unittest.main()

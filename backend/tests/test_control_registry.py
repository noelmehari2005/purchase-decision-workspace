"""Signed registry transport contract; all HTTP is mocked and keys fictional."""
from copy import deepcopy
import hashlib
import hmac
import json
import io
import unittest
from unittest.mock import patch

import httpx

from backend.app import control_registry as registry
from backend.app.control_change import ControlChangeError


class RegistryTests(unittest.TestCase):
    def setUp(self):
        self.secret='ab'*32;self.key=bytes.fromhex(self.secret);self.stamp=1_795_000_000
        self.pointer=registry.initial_pointer('a'*32,'b'*64)
        self.origin='https://pdw-staging-control-registry.fictional.workers.dev';self.seen=[]

    def factory(self,handler):
        return lambda **kwargs:httpx.Client(transport=httpx.MockTransport(handler),**kwargs)

    def client(self,handler):
        return registry.RegistryClient(self.origin,self.secret,'a'*32,'b'*64,client_factory=self.factory(handler),
            clock=lambda:self.stamp,nonce=lambda:'c'*32)

    def response(self,request,pointer,status=200,*,sign=True):
        content=registry.canonical({'pointer':pointer,'etag':registry.fingerprint(pointer) if pointer else None}).encode()
        nonce=request.headers['X-PDW-Nonce']
        signature=hmac.new(self.key,f'{registry.DOMAIN}-RESPONSE\n{nonce}\n{status}\n{hashlib.sha256(content).hexdigest()}'.encode(),hashlib.sha256).hexdigest()
        return httpx.Response(status,content=content,headers={'X-PDW-Response-Signature':signature if sign else 'f'*64})

    def test_signed_read_and_publish_bind_request_body_and_response(self):
        def handler(request):
            self.seen.append(request)
            message=f'{registry.DOMAIN}\nPOST\n{request.url.path}\n{self.stamp}\n'+('c'*32)+'\n'+hashlib.sha256(request.content).hexdigest()
            self.assertEqual(request.headers['X-PDW-Signature'],hmac.new(self.key,message.encode(),hashlib.sha256).hexdigest())
            return self.response(request,self.pointer)
        client=self.client(handler)
        self.assertEqual(client.read(),self.pointer);self.assertEqual(client.publish(self.pointer),self.pointer)
        self.assertEqual([r.url.path for r in self.seen],['/v1/read','/v1/publish'])
        self.assertNotIn(self.secret,self.seen[0].content.decode())

    def test_bad_response_signature_conflict_wrong_deployment_or_oversize_rejected(self):
        handlers=[lambda r:self.response(r,self.pointer,sign=False),lambda r:self.response(r,self.pointer,status=409),
            lambda r:self.response(r,registry.initial_pointer('d'*32,'e'*64)),
            lambda r:httpx.Response(200,content=b'x'*5000)]
        for handler in handlers:
            with self.subTest(handler=handler),self.assertRaises(ControlChangeError):self.client(handler).read()

    def test_initialization_absence_is_explicit_not_an_automatic_new_epoch(self):
        client=self.client(lambda request:self.response(request,None))
        self.assertIsNone(client.read())
        with self.assertRaises(ControlChangeError):client.publish(self.pointer)

    def test_strict_pointer_schema_and_successor_preserve_genesis_and_seal_old_head(self):
        before=deepcopy(self.pointer)
        next=registry.next_pointer(self.pointer,'d'*32,'e'*64,'f'*64,3)
        self.assertEqual(self.pointer,before);self.assertEqual(next['generation'],1)
        self.assertEqual(next['previous_etag'],registry.fingerprint(before))
        self.assertEqual(next['sealed_previous']['root_sha256'],before['root_sha256'])
        for patch in ({'generation':True},{'source_id':'wrong'},{'extra':'data'}):
            with self.subTest(patch=patch),self.assertRaises(ControlChangeError):registry.validate_pointer({**next,**patch})

    def test_invalid_origin_secret_or_transport_failure_does_not_leak(self):
        for origin in ('http://example.com','https://example.com','https://pdw-staging-control-registry.fictional.workers.dev/?x=1',
                       'https://user@pdw-staging-control-registry.fictional.workers.dev'):
            with self.assertRaises(ControlChangeError):registry.RegistryClient(origin,self.secret,'a'*32,'b'*64)
        def private(request):raise RuntimeError('PRIVATE credential header')
        with self.assertRaises(ControlChangeError) as error:self.client(private).read()
        self.assertNotIn('PRIVATE',str(error.exception))

    def test_fixture_scope_is_bound_into_request_signature_and_cli_cancel_never_asks_secret(self):
        def handler(request):
            self.assertEqual(request.url.path,'/v1/fixture/read')
            return self.response(request,None)
        client=registry.RegistryClient(self.origin,self.secret,'a'*32,'b'*64,fixture=True,
            client_factory=self.factory(handler),clock=lambda:self.stamp,nonce=lambda:'c'*32)
        self.assertIsNone(client.read())
        with patch('sys.argv',['registry','--exercise-fixture','--origin',self.origin]),\
                patch('sys.stdin.isatty',return_value=True),patch('builtins.input',return_value='no'),\
                patch('getpass.getpass') as secret,patch.object(registry,'exercise_fixture') as exercise,patch('sys.stdout',io.StringIO()):
            self.assertEqual(registry.main(),1)
        secret.assert_not_called();exercise.assert_not_called()

    def test_only_authenticated_conflict_is_classified_as_rollback_rejection(self):
        def conflict(request):
            raw=b'{"status":"conflict"}'
            message=f'{registry.DOMAIN}-RESPONSE\n'+request.headers['X-PDW-Nonce']+'\n409\n'+hashlib.sha256(raw).hexdigest()
            signature=hmac.new(self.key,message.encode(),hashlib.sha256).hexdigest()
            return httpx.Response(409,content=raw,headers={'X-PDW-Response-Signature':signature})
        with self.assertRaises(registry.RegistryConflictError):self.client(conflict).publish(self.pointer)
        with self.assertRaises(registry.RegistryRequestError) as error:
            self.client(lambda request:httpx.Response(409,json={'status':'conflict'})).publish(self.pointer)
        self.assertEqual(error.exception.http_status,409)
        def offline(request):raise RuntimeError('PRIVATE details')
        with self.assertRaises(registry.RegistryRequestError):self.client(offline).publish(self.pointer)


if __name__=='__main__':unittest.main()

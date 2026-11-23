"""Authenticated independent current-epoch client. No automatic source writes."""
from copy import deepcopy
import hashlib
import hmac
import json
import re
import secrets
import time
from urllib.parse import urlsplit

import httpx

from .backup_staging import SOURCE
from .control_change import ControlChangeError

DOMAIN='PDW-CONTROL-REGISTRY-1'
MAX_BODY=4096


class RegistryConflictError(ControlChangeError):pass


class RegistryRequestError(ControlChangeError):
    def __init__(self,http_status=None):
        self.http_status=http_status
        super().__init__('Independent current control pointer could not be confirmed.')


def _hex(value,n):return isinstance(value,str) and re.fullmatch('[0-9a-f]{'+str(n)+'}',value) is not None
def canonical(value):return json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=True)
def fingerprint(pointer):return hashlib.sha256(canonical(pointer).encode()).hexdigest()


def validate_pointer(p):
    fields={'version','source_id','genesis_epoch','genesis_root_sha256','generation','epoch','root_sha256','previous_etag','sealed_previous'}
    if (not isinstance(p,dict) or set(p)!=fields or type(p['version']) is not int or p['version']!=1 or
            p['source_id']!=SOURCE or not _hex(p['genesis_epoch'],32) or not _hex(p['genesis_root_sha256'],64) or
            type(p['generation']) is not int or not 0<=p['generation']<=1_000_000 or
            not _hex(p['epoch'],32) or not _hex(p['root_sha256'],64)):
        raise ControlChangeError('Independent control pointer rejected.')
    if p['generation']==0:
        valid=(p['epoch']==p['genesis_epoch'] and p['root_sha256']==p['genesis_root_sha256'] and
               p['previous_etag'] is None and p['sealed_previous'] is None)
    else:
        s=p['sealed_previous']
        valid=(_hex(p['previous_etag'],64) and isinstance(s,dict) and set(s)=={'epoch','root_sha256','head_sha256','next_sequence'} and
               all(_hex(s.get(k),n) for k,n in (('epoch',32),('root_sha256',64),('head_sha256',64))) and
               type(s.get('next_sequence')) is int and 1<=s['next_sequence']<=1000 and s['epoch']!=p['epoch'])
    if not valid:raise ControlChangeError('Independent control pointer predecessor rejected.')
    return deepcopy(p)


def initial_pointer(epoch,root):
    return validate_pointer({'version':1,'source_id':SOURCE,'genesis_epoch':epoch,'genesis_root_sha256':root,
        'generation':0,'epoch':epoch,'root_sha256':root,'previous_etag':None,'sealed_previous':None})


def next_pointer(current,epoch,root,head,next_sequence):
    current=validate_pointer(current)
    return validate_pointer({**current,'generation':current['generation']+1,'epoch':epoch,'root_sha256':root,
        'previous_etag':fingerprint(current),'sealed_previous':{'epoch':current['epoch'],'root_sha256':current['root_sha256'],
            'head_sha256':head,'next_sequence':next_sequence}})


def from_environ(env):
    return RegistryClient(env.get('PDW_CONTROL_REGISTRY_ORIGIN'),env.get('PDW_CONTROL_REGISTRY_SECRET'),
                          env.get('PDW_CONTROL_EPOCH'),env.get('PDW_CONTROL_ROOT_SHA256'))


def assert_registered(anchor,env,*,check_remote=True,allow_rotating=False):
    if not isinstance(anchor,dict):raise ControlChangeError('Registered source anchor missing.')
    pointer=validate_pointer(anchor.get('registry_pointer'))
    if (pointer['genesis_epoch']!=env.get('PDW_CONTROL_EPOCH') or
            pointer['genesis_root_sha256']!=env.get('PDW_CONTROL_ROOT_SHA256') or
            pointer['epoch']!=anchor.get('epoch') or pointer['root_sha256']!=anchor.get('root_sha256')):
        raise ControlChangeError('Registered deployment or epoch differs.')
    client=from_environ(env)
    if check_remote:
        registered=client.read();allowed=[pointer]
        if allow_rotating and anchor.get('phase')=='auto_rotating':
            candidate=anchor.get('auto_rotation',{}).get('pointer')
            candidate=validate_pointer(candidate)
            if candidate!=next_pointer(pointer,candidate['epoch'],candidate['root_sha256'],
                                       anchor.get('head_sha256'),anchor.get('next_sequence')):
                raise ControlChangeError('Automatic handover lineage differs.')
            allowed.append(candidate)
        if registered not in allowed:raise ControlChangeError('Independent current epoch differs.')
    return client


class RegistryClient:
    def __init__(self,origin,secret,genesis_epoch,genesis_root,*,client_factory=httpx.Client,clock=time.time,nonce=lambda:secrets.token_hex(16),fixture=False):
        parsed=urlsplit(origin or '')
        if (parsed.scheme!='https' or not re.fullmatch(r'pdw-staging-control-registry\.[a-z0-9-]+\.workers\.dev',parsed.netloc) or
                parsed.path or parsed.query or parsed.fragment or not _hex(secret,64) or
                not _hex(genesis_epoch,32) or not _hex(genesis_root,64)):
            raise ControlChangeError('Independent registry configuration rejected.')
        self.origin=origin;self.key=bytes.fromhex(secret);self.genesis_epoch=genesis_epoch;self.genesis_root=genesis_root
        self.client_factory=client_factory;self.clock=clock;self.nonce=nonce
        if type(fixture) is not bool:raise ControlChangeError('Registry scope rejected.')
        self.fixture=fixture

    def _request(self,path,body):
        http_status=None
        try:
            if self.fixture:path=path.replace('/v1/','/v1/fixture/',1)
            raw=canonical(body).encode('ascii')
            if len(raw)>MAX_BODY:raise ValueError()
            stamp=str(int(self.clock()));nonce=self.nonce()
            if not re.fullmatch('[0-9]{10,12}',stamp) or not _hex(nonce,32):raise ValueError()
            digest=hashlib.sha256(raw).hexdigest()
            message=f'{DOMAIN}\nPOST\n{path}\n{stamp}\n{nonce}\n{digest}'
            signature=hmac.new(self.key,message.encode(),hashlib.sha256).hexdigest()
            with self.client_factory(timeout=httpx.Timeout(10,connect=5),follow_redirects=False,trust_env=False) as client:
                with client.stream('POST',self.origin+path,content=raw,headers={'Content-Type':'application/json',
                    'X-PDW-Timestamp':stamp,'X-PDW-Nonce':nonce,'X-PDW-Signature':signature}) as response:
                    http_status=response.status_code
                    chunks=[];size=0
                    for part in response.iter_bytes():
                        size+=len(part)
                        if size>MAX_BODY:raise ValueError()
                        chunks.append(part)
                    content=b''.join(chunks)
                    expected=hmac.new(self.key,f'{DOMAIN}-RESPONSE\n{nonce}\n{response.status_code}\n{hashlib.sha256(content).hexdigest()}'.encode(),hashlib.sha256).hexdigest()
                    actual=response.headers.get('X-PDW-Response-Signature','')
                    if not hmac.compare_digest(actual,expected):raise ValueError()
                    if response.status_code==409 and json.loads(content)=={'status':'conflict'}:
                        raise RegistryConflictError('Independent registry rejected a conflicting publication.')
                    if response.status_code!=200:raise ValueError()
                    result=json.loads(content)
            if not isinstance(result,dict) or set(result)!={'pointer','etag'}:raise ValueError()
            if result['pointer'] is None:
                if result['etag'] is not None:raise ValueError()
                return None
            pointer=validate_pointer(result['pointer'])
            if (pointer['genesis_epoch']!=self.genesis_epoch or pointer['genesis_root_sha256']!=self.genesis_root or
                    result['etag']!=fingerprint(pointer)):raise ValueError()
            return pointer
        except RegistryConflictError:raise
        except Exception:
            raise RegistryRequestError(http_status) from None

    def read(self):
        return self._request('/v1/read',{'genesis_epoch':self.genesis_epoch,'genesis_root_sha256':self.genesis_root})

    def publish(self,pointer):
        pointer=validate_pointer(pointer)
        if pointer['genesis_epoch']!=self.genesis_epoch or pointer['genesis_root_sha256']!=self.genesis_root:
            raise ControlChangeError('Independent pointer deployment differs.')
        actual=self._request('/v1/publish',pointer)
        if actual!=pointer:raise ControlChangeError('Independent pointer publication differs.')
        return actual


def exercise_fixture(origin,secret,*,client_factory=httpx.Client):
    """Real service contract test in a random isolated metadata-only object."""
    epoch=secrets.token_hex(16);root=secrets.token_hex(32)
    client=RegistryClient(origin,secret,epoch,root,client_factory=client_factory,fixture=True)
    if client.read() is not None:raise ControlChangeError('Fictional registry scope collision.')
    initial=initial_pointer(epoch,root);client.publish(initial)
    if client.read()!=initial:raise ControlChangeError('Fictional initial pointer differs.')
    from concurrent.futures import ThreadPoolExecutor
    candidates=[next_pointer(initial,secrets.token_hex(16),secrets.token_hex(32),secrets.token_hex(32),3) for _ in range(2)]
    def claim(pointer):
        try:return client.publish(pointer)
        except RegistryConflictError:return None
    with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(claim,candidates))
    winners=[p for p in results if p is not None]
    if len(winners)!=1 or client.read()!=winners[0]:raise ControlChangeError('Fictional concurrent publication check failed.')
    successor=winners[0]
    client.publish(successor)  # Exact repeat must be idempotent.
    rejected=False
    try:client.publish(initial)
    except RegistryConflictError:rejected=True
    if not rejected or client.read()!=successor:raise ControlChangeError('Fictional registry rollback check failed.')
    return {'fixture_scope':True,'initialization_verified':True,'forward_publication_verified':True,
            'concurrent_publication_verified':True,'rollback_rejected':True,
            'live_registry_written':False,'source_database_used':False}


def main():
    import argparse
    import getpass
    import sys
    parser=argparse.ArgumentParser(description='Exercise a random fictional independent registry; no app data or live pointer.')
    parser.add_argument('--exercise-fixture',action='store_true',required=True)
    parser.add_argument('--origin',required=True)
    args=parser.parse_args()
    if not sys.stdin.isatty():print('Run privately in an interactive Terminal.');return 1
    print('Creates one random fixture-only metadata object; does not initialize the live registry or connect to Atlas/B2.')
    try:
        if input('Type TEST REGISTRY FIXTURE for one attempt: ')!='TEST REGISTRY FIXTURE':print('Cancelled.');return 1
        secret=getpass.getpass('Independent CONTROL REGISTRY signing secret (64 hex, hidden): ')
        print(json.dumps(exercise_fixture(args.origin,secret)));return 0
    except (Exception,KeyboardInterrupt) as error:
        status=getattr(error,'http_status',None)
        diagnostic=' HTTP='+str(status)+'.' if type(status) is int and 100<=status<=599 else ''
        print('Registry fixture not confirmed.'+diagnostic+' No live registry or source data write was requested.');return 1


if __name__=='__main__':raise SystemExit(main())

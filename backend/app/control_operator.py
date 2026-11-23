"""Private, one-attempt staging operations. Never loads dotenv or main."""
from urllib.parse import quote

import certifi
from pymongo import MongoClient

from .backup_staging import DATABASE,HOST
from .control_change import ControlChangeError
from .control_hooks import configured_controls

APP_USER='pdw_staging_app'


def _with_staging(password,environ,operation,*,client_factory=MongoClient,bootstrap=False):
    if not isinstance(password,str) or not password or environ.get('PDW_CONTROL_JOURNAL_ENABLED')!='1':
        raise ControlChangeError('Staging reconciliation configuration rejected.')
    uri='mongodb+srv://'+APP_USER+':'+quote(password,safe='')+'@'+HOST+'/?authSource=admin&retryWrites=false'
    try:
        with client_factory(uri,tls=True,tlsCAFile=certifi.where(),serverSelectionTimeoutMS=10_000,
                            connectTimeoutMS=10_000,timeoutMS=35_000,appname='pdw-control-operator-once') as client:
            auth=client.admin.command({'connectionStatus':1,'showPrivileges':False})['authInfo']
            if (auth.get('authenticatedUsers')!=[{'user':APP_USER,'db':'admin'}] or
                    auth.get('authenticatedUserRoles')!=[{'role':'readWrite','db':DATABASE}]):
                raise ControlChangeError('Exact staging application role was not confirmed.')
            service=None if bootstrap else configured_controls(client[DATABASE],environ)
            if not bootstrap and service is None:raise ControlChangeError('Control journal is not configured.')
            return operation(client[DATABASE],service)
    except Exception:
        raise ControlChangeError('Staging control operation not confirmed. Inspect journal and anchor before another attempt.') from None


def reconcile_staging(password,environ,*,client_factory=MongoClient):
    return _with_staging(password,environ,lambda db,service:service.reconcile(),client_factory=client_factory)


def bootstrap_staging(password,environ,action,confirmation,*,client_factory=MongoClient):
    from .backup_staging import SOURCE,encryption_key
    from .backup_storage import _token
    from .control_bootstrap import ControlBootstrap,STOPPED_CONFIRMATION
    from .control_fence import MongoControlFence
    from .maintenance_lease import MaintenanceLease
    from . import control_journal as journal
    if (action not in ('prepare','deliver','inspect','activate') or confirmation!=STOPPED_CONFIRMATION or
            environ.get('PDW_RUNTIME')!='staging' or environ.get('PDW_CONTROL_JOURNAL_ENABLED')!='1'):
        raise ControlChangeError('Explicit stopped/drained staging setup operation required.')
    try:
        key=encryption_key(environ.get('PDW_CONTROL_ENCRYPTION_KEY'))
        wid=_token(environ.get('PDW_CONTROL_WRITER_KEY_ID'));wkey=_token(environ.get('PDW_CONTROL_WRITER_APPLICATION_KEY'))
        rid=_token(environ.get('PDW_CONTROL_READER_KEY_ID'));rkey=_token(environ.get('PDW_CONTROL_READER_APPLICATION_KEY'))
        if wid==rid or wkey==rkey:raise ValueError()
    except Exception:raise ControlChangeError('Separate complete control setup credentials required.') from None
    epoch=environ.get('PDW_CONTROL_EPOCH');root=environ.get('PDW_CONTROL_ROOT_SHA256')
    if action=='prepare':
        if epoch is not None or root is not None:raise ControlChangeError('Initial prepare does not accept existing pins.')
    elif not journal._hex(epoch,32) or not journal._hex(root,64):
        raise ControlChangeError('Independently saved initial epoch/root required.')
    mode=environ.get('PDW_CONTROL_ROTATION_MODE','manual')
    if mode not in ('manual','automatic'):raise ControlChangeError('Initial operating model rejected.')
    if mode=='automatic':
        from .control_registry import RegistryClient
        if environ.get('PDW_CONTROL_AUTOMATION_ENABLED')!='1':raise ControlChangeError('Automatic maintenance must be explicitly configured.')
        # Validate origin/secret syntax before freezing source state. Initial
        # prepare has no genesis yet; these placeholders are never published.
        RegistryClient(environ.get('PDW_CONTROL_REGISTRY_ORIGIN'),environ.get('PDW_CONTROL_REGISTRY_SECRET'),
                       epoch or '0'*32,root or '0'*64)
    def operation(db,service):
        from .control_storage import read_history,upload_record
        lease=MaintenanceLease(db,name='control_journal');fence=MongoControlFence(db,lease)
        if action!='prepare':
            anchor=fence.read_anchor()
            if not isinstance(anchor,dict) or anchor.get('epoch')!=epoch or anchor.get('root_sha256')!=root:
                raise ControlChangeError('Saved initial pins differ from the setup reservation.')
        kwargs={'key':key,'source_id':SOURCE,'lease':lease,'fence':fence,
            'upload':lambda blob:upload_record(blob,key,SOURCE,wid,wkey),
            'read_history':lambda ep,rt:read_history(ep,rt,key,SOURCE,rid,rkey)}
        automatic=environ.get('PDW_CONTROL_ROTATION_MODE','manual')=='automatic'
        if automatic and action=='activate':
            from .control_auto import AutomaticBootstrap
            from .control_registry import from_environ
            setup=AutomaticBootstrap(registry=from_environ(environ),**kwargs)
            return setup.activate_registered(epoch,root,confirmation)
        setup=ControlBootstrap(**kwargs)
        if action=='prepare':return setup.prepare(confirmation)
        if action=='activate':return setup.activate(epoch,root,confirmation)
        return getattr(setup,action)()
    return _with_staging(password,environ,operation,client_factory=client_factory,bootstrap=True)


def rotate_staging(password,environ,action,confirmation,*,new_epoch=None,new_root=None,client_factory=MongoClient):
    from .control_bootstrap import STOPPED_CONFIRMATION
    from .control_rotation import ControlRotation
    from . import control_journal as journal
    if action not in ('prepare','deliver','inspect','switch') or confirmation!=STOPPED_CONFIRMATION:
        raise ControlChangeError('Explicit stopped/drained rotation operation required.')
    if action=='switch' and (not journal._hex(new_epoch,32) or not journal._hex(new_root,64)):
        raise ControlChangeError('Exact independently saved new rotation pins required.')
    def operation(db,service):
        from .control_storage import read_history
        coordinator=service.coordinator()
        rotate=ControlRotation(key=coordinator.key,source_id=coordinator.source,
            epoch=coordinator.epoch,root_sha256=coordinator.root,lease=coordinator.lease,fence=coordinator.fence,
            upload=coordinator.upload,clock=coordinator.clock,
            read_history=lambda epoch,root:read_history(epoch,root,coordinator.key,coordinator.source,
                environ['PDW_CONTROL_READER_KEY_ID'],environ['PDW_CONTROL_READER_APPLICATION_KEY']))
        if action=='prepare':return rotate.prepare(confirmation)
        if action=='switch':return rotate.switch(new_epoch,new_root,confirmation)
        return getattr(rotate,action)()
    return _with_staging(password,environ,operation,client_factory=client_factory)


def main():
    import argparse
    import getpass
    import json
    import re
    import sys
    parser=argparse.ArgumentParser(description='Private staging control operator; no business mutation replay.')
    mode=parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--reconcile',dest='operation',action='store_const',const='reconcile')
    for action in ('prepare','deliver','inspect','switch'):
        mode.add_argument('--rotation-'+action,dest='operation',action='store_const',const=action)
    for action in ('prepare','deliver','inspect','activate'):
        mode.add_argument('--bootstrap-'+action,dest='operation',action='store_const',const='bootstrap-'+action)
    parser.add_argument('--epoch')
    parser.add_argument('--root-sha256')
    parser.add_argument('--new-epoch')
    parser.add_argument('--new-root-sha256')
    parser.add_argument('--automatic',action='store_true',help='Independent-registry automatic operating model.')
    parser.add_argument('--registry-origin',help='Public registry origin only; never put a signing secret in arguments.')
    args=parser.parse_args()
    if not sys.stdin.isatty():
        print('Run privately in an interactive Terminal; never pipe credentials.');return 1
    initial=args.operation=='bootstrap-prepare'
    if initial and (args.epoch is not None or args.root_sha256 is not None):
        print('Initial prepare creates new pins; do not supply existing pins.');return 1
    if not initial and (not re.fullmatch('[0-9a-f]{32}',args.epoch or '') or
                        not re.fullmatch('[0-9a-f]{64}',args.root_sha256 or '')):
        print('Use the existing independently saved epoch and baseline SHA-256.');return 1
    if args.operation=='switch':
        if (not re.fullmatch('[0-9a-f]{32}',args.new_epoch or '') or
                not re.fullmatch('[0-9a-f]{64}',args.new_root_sha256 or '')):
            print('Switch requires the independently saved NEW epoch and root SHA-256.');return 1
    elif args.new_epoch is not None or args.new_root_sha256 is not None:
        print('New pins are accepted only for the explicit rotation switch.');return 1
    if args.automatic:
        from urllib.parse import urlsplit
        parsed=urlsplit(args.registry_origin or '')
        if (parsed.scheme!='https' or not re.fullmatch(r'pdw-staging-control-registry\.[a-z0-9-]+\.workers\.dev',parsed.netloc) or
                parsed.path or parsed.query or parsed.fragment):
            print('Automatic mode requires the exact registry HTTPS origin, with no trailing slash.');return 1
        if not (args.operation.startswith('bootstrap-') or args.operation=='reconcile'):
            print('Automatic rotation runs through signed maintenance, not manual pin switching.');return 1
    elif args.registry_origin is not None:
        print('Registry origin requires explicit automatic mode.');return 1
    if not args.operation.startswith('bootstrap-'):
        print('Requires an already bootstrapped journal and its independently saved pins.')
    confirmation='RECONCILE STAGING CONTROLS'
    if args.operation=='reconcile':print('May write one encrypted commit/abort and update its fenced Atlas anchor.')
    else:
        from .control_bootstrap import STOPPED_CONFIRMATION
        confirmation=STOPPED_CONFIRMATION
        print('Keep ALL staging writers stopped and drained throughout initial setup or rotation.')
        print('May freeze/update the journal anchor or deliver one encrypted baseline. No provider expiry rule is changed.')
        print('Save new pins independently and install matching deployment configuration before restarting writers.')
    print('Does not replay account/workspace changes, call Auth0, send email or authorize a restore.')
    try:
        if input('Type '+confirmation+' for one attempt: ')!=confirmation:
            print('Cancelled; no request made.');return 1
        env={'PDW_RUNTIME':'staging','PDW_CONTROL_JOURNAL_ENABLED':'1'}
        if not initial:env.update(PDW_CONTROL_EPOCH=args.epoch,PDW_CONTROL_ROOT_SHA256=args.root_sha256)
        if args.automatic:
            env.update(PDW_CONTROL_ROTATION_MODE='automatic',PDW_CONTROL_AUTOMATION_ENABLED='1',
                       PDW_CONTROL_REGISTRY_ORIGIN=args.registry_origin)
            env['PDW_CONTROL_REGISTRY_SECRET']=getpass.getpass('Independent CONTROL REGISTRY signing secret (64 hex, hidden): ')
        password=getpass.getpass('Existing pdw_staging_app DATABASE PASSWORD (hidden): ')
        prompts=(('PDW_CONTROL_ENCRYPTION_KEY','Saved CONTROL JOURNAL ENCRYPTION key (64 hex, hidden): '),
                 ('PDW_CONTROL_WRITER_KEY_ID','Restricted CONTROL WRITER keyID (hidden): '),
                 ('PDW_CONTROL_WRITER_APPLICATION_KEY','Complete CONTROL WRITER applicationKey (hidden): '),
                 ('PDW_CONTROL_READER_KEY_ID','Restricted CONTROL READER keyID (hidden): '),
                 ('PDW_CONTROL_READER_APPLICATION_KEY','Complete CONTROL READER applicationKey (hidden): '))
        for name,prompt in prompts:env[name]=getpass.getpass(prompt)
        if args.operation=='reconcile':result=reconcile_staging(password,env)
        elif args.operation.startswith('bootstrap-'):
            result=bootstrap_staging(password,env,args.operation.removeprefix('bootstrap-'),confirmation)
        else:result=rotate_staging(password,env,args.operation,confirmation,new_epoch=args.new_epoch,new_root=args.new_root_sha256)
        # Only bounded status fields, no journal content, identity or credentials.
        fields=('reconciled','outcome','offline_restore_authorized','previous_epoch','previous_root_sha256',
                'epoch','root_sha256','baseline_verified','configuration_switch_required','live_access_enabled','journal_ready')
        safe={name:result[name] for name in fields if name in result}
        print(json.dumps(safe));return 0
    except (Exception,KeyboardInterrupt):
        print('Control operation not confirmed. Do not retry blindly: a journal record may have been accepted.')
        return 1


if __name__=='__main__':raise SystemExit(main())

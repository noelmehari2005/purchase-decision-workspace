"""Owner-only, read-only off-site journal inspection; never connects to Atlas."""
from .backup_staging import SOURCE, encryption_key
from .backup_storage import _token
from .control_change import ControlChangeError
from .control_registry import RegistryClient, validate_pointer
from .control_storage import read_history
from . import control_journal as journal


def inspect_current(origin, secret, epoch, root, encryption, reader_id, reader_key,
                    *, registry_factory=RegistryClient, read=read_history):
    key = encryption_key(encryption)
    _token(reader_id)
    _token(reader_key)
    registry = registry_factory(origin, secret, epoch, root)
    pointer = validate_pointer(registry.read())
    if pointer['genesis_epoch'] != epoch or pointer['genesis_root_sha256'] != root:
        raise ControlChangeError('Independent genesis differs.')
    loaded = read(pointer['epoch'], pointer['root_sha256'], key, SOURCE,
                  reader_id, reader_key, max_versions=journal.MAX_RECORDS,
                  inspection_seconds=60)
    if loaded.get('provider_listing_completed') is not True:
        raise ControlChangeError('Complete version listing was not confirmed.')
    state = journal.inspect_history(loaded['records'], key, SOURCE, pointer['root_sha256'])
    if state['epoch'] != pointer['epoch'] or registry.read() != pointer:
        raise ControlChangeError('Current registry changed during inspection; no result confirmed.')
    return {'registry_verified': True, 'provider_listing_completed': True,
            'history_integrity_verified': True, 'generation': pointer['generation'],
            'epoch': pointer['epoch'], 'root_sha256': pointer['root_sha256'],
            'head_sha256': state['head_sha256'], 'record_count': state['next_sequence'],
            'suppression_markers': len(state['deletion_ledger']),
            'unresolved_intent': state['unresolved_intent'] is not None,
            'primary_database_used': False, 'writes_requested': False,
            'history_completeness_verified': False, 'offline_restore_authorized': False}


def main():
    import argparse
    import getpass
    import json
    import sys
    parser = argparse.ArgumentParser(description='Read-only staging registry and encrypted B2 journal inspection.')
    parser.add_argument('--origin', required=True)
    parser.add_argument('--epoch', required=True, help='Independently saved genesis epoch.')
    parser.add_argument('--root-sha256', required=True, help='Independently saved genesis root.')
    args = parser.parse_args()
    if not sys.stdin.isatty():
        print('Run privately in an interactive Terminal.'); return 1
    print('Reads the current signed registry and encrypted B2 controls only; no Atlas, upload, restore or deletion.')
    print('Integrity and a stable registry do not establish completeness or authorize recovery.')
    try:
        if input('Type INSPECT STAGING JOURNAL for one attempt: ') != 'INSPECT STAGING JOURNAL':
            print('Cancelled; no request made.'); return 1
        secret = getpass.getpass('Saved CONTROL REGISTRY signing secret (hidden): ')
        key = getpass.getpass('Saved CONTROL JOURNAL encryption key (hidden): ')
        reader_id = getpass.getpass('B2 CONTROL READER keyID (hidden): ')
        reader_key = getpass.getpass('Complete B2 CONTROL READER applicationKey (hidden): ')
        result = inspect_current(args.origin, secret, args.epoch, args.root_sha256, key, reader_id, reader_key)
        print(json.dumps(result)); return 0
    except (Exception, KeyboardInterrupt):
        print('Off-site journal inspection not confirmed. No writes were requested.'); return 1


if __name__ == '__main__':
    raise SystemExit(main())

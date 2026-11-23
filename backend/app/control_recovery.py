"""Primary-independent off-site recovery drill, local disposable quarantine only."""
import hashlib
import re
from uuid import uuid4

from pymongo import MongoClient

from .backup_archive import BackupError, local_uri, restore_test_database
from .backup_recovery import download_archive, verify_local_restore
from .backup_staging import SOURCE, encryption_key
from .backup_storage import _token
from .control_quarantine import quarantine_plan
from .control_registry import RegistryClient, validate_pointer
from .control_storage import read_history


def offsite_plan(*, file_name, sha256, archive_encryption, archive_reader_id, archive_reader_key,
                 origin, secret, epoch, root, head, control_encryption, control_reader_id,
                 control_reader_key, download=download_archive, registry_factory=RegistryClient,
                 read=read_history):
    archive_key = encryption_key(archive_encryption)
    control_key = encryption_key(control_encryption)
    for value in (archive_reader_id, archive_reader_key, control_reader_id, control_reader_key): _token(value)
    if not re.fullmatch('[0-9a-f]{64}', head or ''):
        raise BackupError('Independently observed journal head required.')
    registry = registry_factory(origin, secret, epoch, root)
    pointer = validate_pointer(registry.read())
    if pointer['genesis_epoch'] != epoch or pointer['genesis_root_sha256'] != root:
        raise BackupError('Independent genesis differs.')
    blob = download(file_name, sha256, archive_reader_id, archive_reader_key)
    if hashlib.sha256(blob).hexdigest() != sha256: raise BackupError('Archive fingerprint differs.')
    loaded = read(pointer['epoch'], pointer['root_sha256'], control_key, SOURCE,
                  control_reader_id, control_reader_key, inspection_seconds=60)
    if loaded.get('provider_listing_completed') is not True:
        raise BackupError('Independent journal listing incomplete.')
    result = quarantine_plan(blob, archive_key, loaded['records'], control_key, SOURCE,
                             pointer['root_sha256'], head)
    if registry.read() != pointer: raise BackupError('Current epoch changed during drill preparation.')
    return result


def restore_quarantine(result, *, uri='mongodb://127.0.0.1:27017', client_factory=MongoClient):
    safe_uri = local_uri(uri)
    if (result.get('source_id') != SOURCE or result.get('journal_integrity_verified') is not True or
            result.get('pinned_head_matched') is not True or
            any(result.get(k) is not False for k in ('history_completeness_verified',
                'offline_restore_authorized', 'primary_database_used', 'live_access_enabled'))):
        raise BackupError('Isolated off-site quarantine result required.')
    name = 'pdw_restore_test_' + uuid4().hex
    owner = uuid4().hex
    with client_factory(safe_uri, serverSelectionTimeoutMS=3000, timeoutMS=30_000) as client:
        client.admin.command('ping')
        target = client[name]
        if target.list_collection_names(): raise BackupError('Disposable target already exists.')
        try:
            restore_test_database(target, result['plan'], exercise_owner=owner)
            visible = verify_local_restore(target, result['plan'])
            if target.control_journal_state.count_documents({}):
                raise BackupError('A source control anchor was restored.')
            summary = {'download_sha256_verified': True, 'archive_authenticated': True,
                'journal_integrity_verified': True, 'pinned_head_matched': True,
                'restore_verified': True, 'restored_visible_workspaces': visible,
                'restored_reviews': len(result['plan']['snapshots']), 'restored_sessions': 0,
                'suppression_markers': len(result['plan']['deletion_ledger']),
                'unresolved_intent_restricted': result['unresolved_intent_restricted'],
                'primary_database_used': False, 'provider_writes_requested': False,
                'history_completeness_verified': False, 'offline_restore_authorized': False,
                'live_access_enabled': False}
        finally:
            if target.restore_manifest.find_one({'_id': 'quarantine', 'exercise_owner': owner}):
                client.drop_database(name)
            elif target.list_collection_names():
                raise BackupError('Local target cleanup ownership not confirmed; keep it quarantined.')
        return {**summary, 'disposable_target_removed': True}


def main():
    import argparse
    import getpass
    import json
    import sys
    parser = argparse.ArgumentParser(description='Restore off-site inputs into a disposable LOCAL quarantine; never contacts Atlas.')
    for name in ('file', 'sha256', 'origin', 'epoch', 'root', 'head'): parser.add_argument('--' + name, required=True)
    args = parser.parse_args()
    if not sys.stdin.isatty(): print('Run privately in an interactive Terminal.'); return 1
    print('Reads encrypted B2 archive/journal and signed registry; restores only to a NEW random loopback test database.')
    print('Removes only that owned test database afterward. No Atlas access, live restore, provider upload or deletion.')
    print('This drill does not establish completeness or authorize a production recovery.')
    phase = 'confirmation'
    try:
        if input('Type RESTORE OFFSITE QUARANTINE for one attempt: ') != 'RESTORE OFFSITE QUARANTINE':
            print('Cancelled; no request made.'); return 1
        values = {}
        prompts = [('archive_encryption', 'Saved BACKUP ENCRYPTION key'),
                   ('archive_reader_id', 'B2 ARCHIVE READER keyID'),
                   ('archive_reader_key', 'Complete B2 ARCHIVE READER applicationKey'),
                   ('secret', 'Saved CONTROL REGISTRY signing secret'),
                   ('control_encryption', 'Saved CONTROL JOURNAL encryption key'),
                   ('control_reader_id', 'B2 CONTROL READER keyID'),
                   ('control_reader_key', 'Complete B2 CONTROL READER applicationKey')]
        for name, prompt in prompts: values[name] = getpass.getpass(prompt + ' (hidden): ')
        phase = 'off-site-inputs'
        result = offsite_plan(file_name=args.file, sha256=args.sha256, origin=args.origin,
                             epoch=args.epoch, root=args.root, head=args.head, **values)
        phase = 'local-quarantine-and-cleanup'
        print(json.dumps(restore_quarantine(result))); return 0
    except (Exception, KeyboardInterrupt):
        print('Off-site drill not confirmed at ' + phase + '. No Atlas/provider writes requested.')
        if phase == 'local-quarantine-and-cleanup':
            print('An owned local quarantine may remain; do not connect the app to it.')
        return 1


if __name__ == '__main__': raise SystemExit(main())

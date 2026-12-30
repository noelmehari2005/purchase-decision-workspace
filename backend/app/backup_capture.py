"""Read-only snapshot capture primitive; not connected to a hosted job or CLI."""
import time

from bson import BSON
import pymongo
from pymongo import ReadPreference

from .backup_archive import BackupError, COLLECTIONS, MAX_BYTES, MAX_ROWS, seal


def capture_archive(database,encryption_key,source_id,*,clock=None):
    """Read saved data and the narrow role ledger in one MongoDB snapshot.

    Requires a snapshot-capable replica set/server and a read-only database
    credential supplied by the caller. Unsupported/expired snapshots fail;
    there is deliberately no fallback to independent ordinary reads.
    """
    stamp=time.time() if clock is None else clock
    # Validate key/source/timestamp before contacting the database.
    seal({name:[] for name in COLLECTIONS},encryption_key,source_id,clock=stamp)
    rows={name:[] for name in COLLECTIONS}
    # Reserve metadata room; final serialization has an exact independent cap.
    estimated_bytes=4096
    try:
        db=database.with_options(read_preference=ReadPreference.PRIMARY)
        with pymongo.timeout(35), database.client.start_session(snapshot=True) as session:
            for name in (*COLLECTIONS,'evidence_heads_v3','evidence_records_v3'):
                if name not in rows:rows[name]=[]
                row_limit=MAX_ROWS
                if name=='evidence_heads_v3':row_limit=min(row_limit,1)
                if name=='evidence_records_v3':
                    from .role_records import MAX_RECORDS
                    row_limit=min(row_limit,MAX_RECORDS)
                with db[name].find({},session=session).batch_size(100).max_time_ms(20_000) as cursor:
                    for row in cursor:
                        # Includes conservative BSON array index/type overhead.
                        estimated_bytes+=len(BSON.encode(row))+(96 if name=='evidence_records_v3' else 32)
                        if estimated_bytes>MAX_BYTES or len(rows[name])>=row_limit:
                            raise BackupError('Backup capture bounds exceeded.')
                        rows[name].append(row)
        evidence={name:rows.pop(name) for name in ('evidence_heads_v3','evidence_records_v3')}
        if any(evidence.values()):
            from .role_records import graphs, sha
            graphs(evidence)
            rows['evidence_heads_v3']=evidence['evidence_heads_v3']
            rows['evidence_records_v3']=[{**row,'_id':sha([row['partition'],row['record_id']])}
                                         for row in evidence['evidence_records_v3']]
        return seal(rows,encryption_key,source_id,clock=stamp)
    except BackupError:
        raise
    except Exception:
        raise BackupError('Consistent backup capture failed.') from None

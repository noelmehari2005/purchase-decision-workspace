# Independent deletion controls: implementation in progress

Status, November 22, 2026: **local implementation; hosted live controls remain disabled**. The owner has confirmed 36 distinct real isolated database cases, including automatic rotation, registered initial activation and quota concurrency. The independent Cloudflare registry is deployed and its real fixture contract passed initialization, forward publication, concurrent publication and rollback rejection. Its service flag is `1` and live flag remains `0`. No real control object, live registry pointer, recovery authority or control rollout has been created. Existing daily encrypted archives and their monitor keep their deployed configuration. Earlier live read-only capture and fictional B2 transport evidence are recorded below. This is not yet complete live primary-loss recovery readiness.

## Safety requirement

The daily archive is not the authority for current deletion policy. An account request, restoration, workspace deletion or purge may occur after it was captured. A second daily checkpoint alone has the same gap. A recent timestamp also cannot prove that a control copy includes every acknowledged change. Do not refresh a checkpoint's timestamp on download, treat an upload acknowledgement as latest-state proof, or reopen a restored database merely because a checkpoint decrypts.

The next layer must durably preserve restrictive intent before acknowledging the corresponding local mutation, distinguish committed cancellations from incomplete operations, detect missing/forked/reordered history, and freeze/verify a complete independent control history during recovery. Unknown completion must remain restricted. It must retain immutable deletion/backup-removal deadlines and provider-cleanup retry state, while excluding old login sessions and queued notices. No cancellation can undo a completed purge or erase an existing suppression marker. Any rollout requires tested mutation integration, separate narrowly scoped credentials, a storage/retention policy and an isolated recovery drill before enabling live access.

## Prepared checkpoint primitive

`backend.app.backup_controls` uses a purpose-separated `PDWCONTROL1` AES-256-GCM envelope with fresh nonces, authenticated source identity and capture time, a one-MiB/10,000-record-per-list ceiling and a 30-day cryptographic validity window. Purpose separation prevents an ordinary archive being accepted as a checkpoint or vice versa. The cryptographic validity window is not physical object expiration.

Capture uses one primary MongoDB snapshot across three projected reads: minimal user lifecycle fields, deletion-ledger fields, and deleted-workspace tombstones. The tombstone read covers the gap between the atomic workspace delete and later ledger cleanup. Existing ledger cutoff fields win over synthesized tombstones. Snapshot errors, malformed ownership, invalid recovery state, duplicate IDs and size limits fail closed without ordinary-read fallback or source writes.

Active users contribute only their ID, state and optional restoration timestamp. Pending/purging states additionally preserve deletion identifiers, original timestamps/deadlines and the provider subject needed for a future cleanup retry. Those provider identifiers remain inside the encrypted envelope. Emails, active provider profiles, workspace contents, historical reviews, notices, session records, tokens and leases are omitted. Neither current lifecycle code nor the hosted restore path is changed.

The existing exact read-only staging connection guard was factored into `backup_staging.read_staging`; `capture_staging` retains its key validation and existing behavior. `fresh_controls` preserves the original authenticated capture time and rejects checkpoints older than five minutes. There is deliberately no stale/offline override. Durable latest-state verification remains a separate unfinished requirement.

## Owner-run read-only capture proof

Run locally before provisioning off-site control storage:

```sh
cd ~/Documents/Portfolio/purchase-decision-workspace
.venv/bin/python -m backend.app.backup_controls --check-capture
```

Type `CHECK CONTROL CAPTURE`, then privately enter the existing saved 64-character backup encryption key and the original password for `pdw_staging_backup`. No Docker, B2 credential, new secret or Render deployment is needed. The tool verifies its own authenticated principal has exactly `read@pdw_staging`, captures minimal controls consistently, encrypts/decrypts in memory and validates the freshness gate. It saves/uploads nothing, sends no email, requests no deletion and performs no database write. Share only its final safe summary, not prompts filled with credentials.

This check passed with the owner-reported result above. It proves live capture/encryption only. `durable_controls_verified=false` and `offline_restore_authorized=false` must remain false until the independent history and recovery barrier are implemented and verified. The source may be unavailable during a real disaster; this diagnostic is not the recovery procedure.

## Prepared journal and storage proof

`control_journal` models one bounded serialized history with a pinned baseline fingerprint, explicit epoch, monotonic sequence/time and ciphertext-hash predecessors. Each change is prepared before its local effect and committed only after its outcome is known. The journal module builds and verifies records; the separate default-off `control_hooks` integration now supplies the guarded app mutations described below. One unresolved intent prevents another candidate intent. A missing outcome remains explicitly unresolved. A definite no-effect result may later be recorded as an abort; ambiguous database/network failures must never be treated as an abort. Exact account/workspace ownership and lifecycle transitions are checked. Cancellation requires an unexpired pending state; purge requires the original deadline; a suppression marker is never erased or extended.

Records use a separate `PDWJOURNAL1` AES-GCM purpose. The prototype caps history at 1,000 records/eight MiB and an epoch at 90 days, with one-MiB individual records. The 90-day journal validity is a local prototype bound, not an activated storage-retention policy or a change to the 27+1-day archive lifecycle. Before storing real control history, retention, key rotation and epoch rollover must be reviewed and implemented. The earlier 30-day epoch proposal was rejected by a boundary test because it ended at the account-recovery deadline.

**Integrity is not completeness.** A correctly authenticated older prefix can still omit newer changes. Even a completed provider version listing does not establish a recovery freeze, prevent concurrent writers or prove that all acknowledged app changes passed through this journal. The inspection result deliberately reports `history_completeness_verified=false` and `offline_restore_authorized=false`, omits a fresh `captured_at` grant, and cannot pass the existing restore gate. The next required layer is a tested write-ahead integration/serialization mechanism plus an operator-verified freeze/drain/completeness barrier. Unknown prepared changes must remain restricted in any future restore planner. Do not add an override that relabels the baseline as current.

`control_storage` uses only `controls/<epoch>/<ciphertext-SHA256>.pdwcontrol` in the existing private bucket. Exact writer capability set: `listBuckets`, `writeFiles`; reader: `listBuckets`, `listFiles`, `readFiles`. Both require this bucket and `controls/` exactly; archive, master/account-wide, delete-capable or broader keys are rejected. Upload acknowledgement checks bucket/name/size/checksum; uploads are never automatically retried. Readback completes paginated all-version enumeration for one explicit epoch, authenticates every downloaded version, deduplicates only byte-identical retries, and rejects hidden markers, forks, gaps, wrong content-addresses and malformed/out-of-scope records. A 90-second inspection budget, streaming object-size bounds and aggregate limits prevent unbounded work. No reader key, authorization token or encryption key is placed in an object name or URL.

The proposed new keys are separate from the existing archive keys. The owner may provision them privately with:

```sh
cd ~/Documents/Portfolio/purchase-decision-workspace
.venv/bin/python -m backend.app.backup_keys --create-control-pair
```

Type `CREATE CONTROL KEYS`. The command uses the owner's existing B2 Master keyID/applicationKey privately in memory to create two 90-day restricted keys, then displays only the NEW control credentials for the owner to save. Store `pdw-staging-control-writer` and `pdw-staging-control-reader` separately, retaining each keyID and full applicationKey. Do not run this credential-displaying CLI through agent tools or share its output. No master key rotation, upload, grant to Render or live activation is requested. Key creation is not retried automatically; inspect partial creation before repeating after an error.

The owner confirmed both control key pairs are saved. The separate owner-run `backend.app.control_storage --exercise-fixture` command requires `UPLOAD CONTROL FIXTURE` confirmation and the four hidden control-key values. It uploads one small fictional encrypted baseline, downloads/authenticates its exact content-addressed history, and discards its temporary encryption key. It never connects to Atlas, captures real app data, changes lifecycle rules, sends email or enables recovery. The fictional encrypted object remains until separately expired/deleted; no `controls/` retention rule exists yet. Real-control upload remains blocked on retention and integration review. The owner completed the fictional exercise: `controls/32544ce60a7d6494cbc9c0a800bfc3ca/f32e2a8ad0346afced63f09e2f91fc1dc8e5bfa9bd9a94587bcbb604f60399ff.pdwcontrol`, 400 bytes, SHA-256 `f32e2a8ad0346afced63f09e2f91fc1dc8e5bfa9bd9a94587bcbb604f60399ff`. Upload acknowledged; fixture roundtrip, completed provider listing and authenticated history integrity verified. Real control upload, durable live-control verification and offline restore authorization remained false. This verifies both actual restricted key scopes through their authorization responses, not just their local names. The temporary fixture encryption key was discarded; the fictional object remains pending separate expiration/deletion handling.

Provider endpoints and scoping checked against [download-by-ID](https://www.backblaze.com/apidocs/b2-download-file-by-id), [all-version listing](https://www.backblaze.com/apidocs/b2-list-file-versions) and [key creation](https://www.backblaze.com/apidocs/b2-create-key) on November 22. No claim of provider consistency beyond completed observed listing is made by this prototype.

## Validation

Targeted checks cover confidentiality, nonce uniqueness, purpose/source/key mismatches, corruption, exact expiry/freshness boundaries, schema/privacy filtering, pending/purging deadlines, newer-deletion suppression, snapshot-only reads, tombstone/ledger races, immutable cutoff preservation, bounded capture, partial failure and redacted CLI output. The subsequent journal/storage checks add missing/reordered/forked/prefix-only histories, interrupted cancellation, purge boundaries, cross-owner rejection, all-version pagination/deduplication, deadlines, scope/acknowledgement mismatch and no automatic retry. On November 22, these plus existing archive/capture/staging/daily-job/key checks discovered 81 tests: 79 passed and two existing opt-in MongoDB cases skipped. No new live provider request occurred in these tests. The live read-only capture passed separately; the real-provider fictional storage roundtrip passed separately. Real control upload, mutation integration and primary-loss recovery remain unverified.

## Guarded change coordinator: real transaction proof pending

`control_change.ControlChange` and `control_fence.MongoControlFence` are now implemented as unconnected, dependency-injected components. The coordinator obtains an owner-fenced global lease, loads an independently enumerated authenticated history, checks its head/sequence against the pinned Mongo anchor, validates the candidate intent, delivers that encrypted intent off-site, renews ownership and reserves the exact prepared fingerprint. It never runs a bare mutation callback outside the fence adapter.

The Mongo fence uses a mandatory snapshot-read/majority-write transaction. In that same transaction it conditionally writes the still-owned, unexpired lease and exact journal anchor before local changes, runs the supplied mutation with the session, verifies the intended policy effect (or definite unchanged precondition) within the same session, and records the local outcome. Transaction work has a 30-second client budget and a five-second commit bound. There is no standalone-Mongo or ordinary-write fallback. Actual app mutation callbacks are now wired behind the default-off guard and must pass the added real integration cases and remaining coverage/security review before activation.

Only a verified definite no-effect outcome may produce an abort record. A database exception, lease loss or ambiguous provider timeout never invents an abort or automatic retry. After a confirmed local effect, a committed journal outcome must be acknowledged and its final head stored before returning success. Missing/uncertain acknowledgement, inconsistent local anchor or unresolved intent blocks further coordinated changes pending explicit reconciliation. Release only touches the same lease owner; release failures do not erase expiry/ownership guards or expose errors. This coordinator is not an offline recovery seal or an epoch rollover mechanism.

On November 22, targeted checks discovered 99 tests: 92 passed and seven opt-in database cases skipped (five new replica-set cases and two existing cases). The coordinator/fence fault tests cover ordering, wrong pins/heads, busy/unready anchors, incomplete listing, lease loss after upload, uncertain prepare/database/commit results, definite no-effect outcomes, mandatory transaction options and no fallback. The real-provider fictional storage test was already completed separately, with no app data uploaded.

The new transaction tests need a MongoDB replica set. `compose.control-tests.yaml` uses the same official `mongo:8.0` image as the existing local setup, but a separate `pdw-control-tests` project, loopback port 27018, a memory-backed `/data/db`, no app volume and a single-node test replica set. Its health check initializes that replica set only inside its disposable test container. Tests use a fixed loopback URI, random `pdw_control_test_<UUID>` databases with ownership manifests and fake transport/identity values. They do not read `.env`, Atlas, B2, Auth0 or SMTP. They remove only their own fixture databases.

Owner command (start Docker Desktop first):

```sh
cd ~/Documents/Portfolio/purchase-decision-workspace
docker compose -p pdw-control-tests -f compose.control-tests.yaml up -d --wait
PDW_TEST_CONTROL_MONGO=1 .venv/bin/python -m unittest backend.tests.test_control_change_mongo -v
```

Expected five real cases: successful transaction/commit, rollback on verifier failure with unresolved remote intent retained, definite revision miss/abort, replaced-owner rejection before local writes, and one winner among simultaneous coordinators. Send only the final test summary/error. Afterward the isolated container can be removed with:

```sh
docker compose -p pdw-control-tests -f compose.control-tests.yaml down
```

This does not stop/remove the existing workspace MongoDB service. No hosted deploy, real-control upload, new retention rule or live mutation activation is requested. Next gates remain real transaction evidence, app mutation integration, immutable recovery freeze/drain proof, independently pinned epoch tracking, retention/rollover review and an isolated primary-unavailable recovery drill.


## Owner transaction result and default-off app hooks — November 22

The owner ran the five original isolated replica-set coordinator cases successfully: 5 tests, 0.932 seconds, OK. This is real transaction evidence, separate from the earlier mock tests. The fictional B2 storage roundtrip also passed independently. These proofs do not enable hosted control preservation.

`control_hooks` now implements guarded identity registration, account deletion request/cancellation, workspace deletion and account purge/provider retry. The existing entry points in `identity`, `lifecycle` and `repositories` dispatch there only when explicitly configured. With no anchor and no enable flag, the legacy paths remain in use. With a persisted anchor, removing the flag is a fail-closed configuration error, not a bypass into untracked control changes. The factory pins staging database/source/epoch/root and distinct control key pairs; it does not authenticate with B2 merely to construct a service.

An affected owner's private session use is rejected while its journal anchor records a prepared/applied/uncertain operation. The reservation now records its internal owner ID; completion removes that field. Unrelated owners retain private access during a known other-owner operation. A missing bootstrap anchor, wrong pins, unknown/frozen phase, or flag removal blocks private access; it never silently grants ordinary access. Bootstrap and independently complete recovery verification remain unimplemented and must precede any activation.

Account request and cancellation update state and revoke old-generation sessions inside the fenced transaction. Cancellation checks the recovery deadline again at the actual local mutation, after network delivery; a deadline that expires during the upload cannot be bypassed by an earlier authorization timestamp. Journal intent timestamps allow a bounded preparation interval without moving the original 30-day recovery deadline. Revision misses use verified no-effect aborts; exceptions/ambiguous results stay unresolved.

Workspace deletion transactionally tombstones the revision-checked document, records suppression and removes owned reviews. Idempotent deletion does not create a new marker or move its timestamp. Subsequent derivative cleanup must first confirm independent suppression. Account purge records original recovery and backup-removal cutoffs with local private-data removal in its first guarded transaction. Provider deletion is outside the transaction, only after independent policy and empty private collections are confirmed. Provider failure keeps the account purging with the original immutable cutoff. A later guarded completion strips the provider identity to a deleted marker; no rollback or retry can reopen recovery.

The local full backend discovery was run with ignored dotenv loading disabled:

```sh
PYTHON_DOTENV_DISABLED=1 .venv/bin/python -m unittest discover -s backend/tests -t .
```

Result: 334 discovered, 284 passed and 50 opt-in integration cases skipped. No provider or live source requests were made by those offline tests. `git diff --check` passed. A tool-side attempt at the new local database cases could not reach the loopback test port (OS permission denial); its setup failures are not application-test results. The fixture now detects this explicit denial early and skips rather than repeating selection timeouts. A refused/unready server still fails normally. Owner-side real integration remains necessary.

Seven new isolated app-path cases cover account request/cancellation and session removal, guarded registration, owned workspace/history deletion, delivery failure without source mutation, affected-owner access denial after uncertain commit, a recovery deadline expiring during delivery, and provider retry with immutable purge/backup cutoffs. Rerun these with the five coordinator cases because the reservation was extended to bind the affected owner:

```sh
cd ~/Documents/Portfolio/purchase-decision-workspace
docker compose -p pdw-control-tests -f compose.control-tests.yaml up -d --wait
PYTHON_DOTENV_DISABLED=1 PDW_TEST_CONTROL_MONGO=1 .venv/bin/python -m unittest backend.tests.test_control_change_mongo backend.tests.test_control_hooks_mongo -v
```

Owner result on November 22: **12 tests in 7.430 seconds, OK**, including all seven guarded app-path cases and the five coordinator cases. These used no credentials, Atlas/B2/Auth0/email calls, or existing app databases. This remains a local implementation, not a request to commit/deploy or turn on `PDW_CONTROL_JOURNAL_ENABLED`. Remaining gates: guarded bootstrap and epoch tracking, uncertain-outcome reconciliation, complete recovery freeze/drain verification, retention/rollover and resource-budget review, and a primary-unavailable isolated restore drill. Do not upload real controls or activate the feature before those gates are addressed.

## Interrupted operation reconciliation adapter — November 22

`ControlChange.reconcile` now handles one interrupted operation under the same global lease. It validates the independently listed authenticated chain against the exact pinned epoch, root, anchor head, sequence, operation and affected owner. It does not replay the original business mutation or call the identity provider. This is an internal dependency-injected adapter; a production operator command and operation-specific source verifiers are still required before operator use is supported.

The persisted Mongo transaction phase determines the required proof. An `applied` operation needs its actual source effect verified in a new snapshot/majority transaction before a commit can be delivered or its existing acknowledged journal outcome reused. `prepared` and `effect_absent` require proof of unchanged source before abort. A prepare that reached B2 before reservation can be reserved and resolved only after that same no-effect proof. Unknown phases, inconsistent source, wrong owner/pins, later unexpected records or a contradictory remote outcome remain blocked. Lost acknowledgements are not retried automatically. Each source verifier runs inside the lease-guarded anchor transaction; it cannot be replaced with an operator's assertion that a mutation probably succeeded.

An already stored commit/abort is reused without a second outcome upload. A ready matching anchor is a no-op, explicitly reporting `offline_restore_authorized=false`. This is not independent completeness proof: a suspended former writer can still attempt a late upload after lease loss, so all writer processes must be stopped and drained for a future recovery barrier. A late fork remains an error, never a reason to select a preferred history.

Offline backend discovery after these additions: **345 discovered, 291 passed, 54 opt-in integration cases skipped**. The 20 coordinator/fence fault tests passed, including reconciliation failures and same-session source proof. The owner separately ran the four new real replica-set reconciliation cases on November 22: **4 tests in 0.959 seconds, OK**. Owner command (the agent environment blocks this loopback port):

```sh
cd ~/Documents/Portfolio/purchase-decision-workspace
docker compose -p pdw-control-tests -f compose.control-tests.yaml up -d --wait
PYTHON_DOTENV_DISABLED=1 PDW_TEST_CONTROL_MONGO=1 .venv/bin/python -m unittest backend.tests.test_control_change_mongo.MongoControlReconciliationTests -v
```

These cover orphan prepare/no-effect abort, rolled-back transaction without replay, accepted commit reuse, and contradictory source/replaced lease rejection. They use the same isolated fictional fixture as the twelve passing cases. No hosted change, real-control upload, or activation is requested.

Together, the owner has now confirmed 16 real database cases across the coordinator, guarded app paths and reconciliation adapter. This completes the adapter's current database validation, not the overall independent-recovery feature. The next implementation gate is operation-specific production source verification and an operator entry point; the current app-path verifier closures cannot simply be reused after a process restart because some depend on original in-memory rows and expected revisions. Bootstrap, stopped/drained writer verification, current epoch tracking, retention/rollover and resource-budget review, and a primary-unavailable isolated restore exercise remain required before hosted activation.

## Restart-safe source checks and private operator command — November 22

`control_verify.SourceVerifier` implements persisted source checks for all six operations. The coordinator constructs it from the authenticated committed journal prefix **before** the interrupted prepare. It receives neither an outcome-inferred precondition nor original process closures. In the fenced transaction it compares the projected source account and the owner's complete bounded suppression set to that prefix plus the confirmed operation's effects. Extra/conflicting suppression records block reconciliation rather than being discarded.

Registration verifies the issuer/subject-derived owner; an unapplied registration requires no owner or orphaned private data. Workspace deletion verifies ownership, tombstone timestamp, absent content and absent owned reviews; an unapplied workspace intent may abort when the workspace remains live and unsuppressed, even if ordinary edits advanced its revision. Account request/cancellation require current lifecycle state and absence of old-generation sessions; cancellation must have cleared its old deadline/ID and cancelled its notice. Purge checks require all five private collections empty, minimal source state and exact immutable cutoffs/completion marker. Uncertain provider cleanup remains pending; reconciliation never calls Auth0 or repeats a business mutation.

`JournaledControls.reconcile()` binds that verifier to the existing coordinator. No web route or scheduler calls it. `control_operator` supplies an interactive one-attempt command for an **already bootstrapped** staging journal. It uses the fixed Atlas host/database and checks the exact application `readWrite` role before constructing the guarded service. It never imports the application entry point or loads dotenv. Password, control encryption key and restricted control writer/reader credentials are hidden prompts; command-line epoch/root values must come from independently saved current pins. The command may append an encrypted outcome and advance the transaction-fenced anchor, so it requires an explicit typed confirmation. Exceptions and output are redacted to bounded status fields. Do not run it now: there is no real bootstrapped journal or approved live activation yet.

Validation: **358 backend tests discovered, 300 passed, 58 opt-in database cases skipped**. The new source-verifier/operator checks and existing coordinator/fence checks passed. The owner separately ran the four real restart cases on November 22: **4 tests in 1.188 seconds, OK**, bringing the confirmed isolated database total to 20. Owner command:

```sh
cd ~/Documents/Portfolio/purchase-decision-workspace
docker compose -p pdw-control-tests -f compose.control-tests.yaml up -d --wait
PYTHON_DOTENV_DISABLED=1 PDW_TEST_CONTROL_MONGO=1 .venv/bin/python -m unittest backend.tests.test_control_hooks_mongo.MongoControlRestartTests -v
```

These discard service instances and original callbacks before reconciliation, then reconstruct from the persisted database and fake encrypted off-site transport. They cover registration/workspace deletion, request/cancellation, both purge stages without repeated provider deletion, and stale-session/extra-suppression rejection. They use only random local fictional databases. No new credentials, hosted requests or real uploads are needed. After this gate, initial setup and independent current-history/freeze verification are still required before any hosted activation.

## Staged initial baseline adapter — November 22

`ControlBootstrap` initially provided prepare, one-attempt deliver, and inspect operations, with no activation method or live route. A separate guarded activation method has since been added, as recorded below; there remains no live route or automatic activation. Preparation requires the operator to acknowledge that **all source writers have been stopped and drained**. That acknowledgement is recorded as an operator prerequisite, not machine proof of Render process state. An old process that already passed legacy configuration checks is not fenced merely by creating an anchor; hosted setup must not proceed until its deployment processes and other maintenance writers are stopped and drained.

Within one snapshot/majority transaction, preparation checks that no anchor exists, inserts a fail-closed setup reservation, reads the bounded minimal source policy and tombstones, encrypts the baseline and persists its immutable candidate/pins. Invalid capture rolls back the new reservation. Existing anchors cannot be overwritten or replaced. `read_control_rows` is shared with the existing read-only checkpoint capture, preserving its projection, bounds and tombstone/ledger cutoff rules.

Delivery records `delivery_started` transactionally before one upload attempt. It checks the acknowledgement and reads back the exact independently enumerated baseline. In another lease-guarded transaction it compares the current source policy against that candidate before setting the anchor to `staged`. Any drift or incomplete listing leaves it blocked. An accepted-but-unacknowledged upload can be resolved by inspection without creating a new baseline or repeating the upload. A definite pre-upload failure also remains blocked for explicit operator review rather than an automatic retry. The anchor remains frozen even after verification: all status results explicitly report `live_access_enabled=false` and `offline_restore_authorized=false`. Current hosted configuration has not changed.

Five offline initial-setup fault tests and the existing checkpoint tests passed. The owner ran the three real Mongo setup cases on November 22: **3 tests in 0.616 seconds, OK**, bringing the confirmed isolated database total to 23. These cover atomic baseline capture/staging, accepted-upload inspection without replacement, and invalid capture rollback/source-drift rejection. Owner command:

```sh
cd ~/Documents/Portfolio/purchase-decision-workspace
docker compose -p pdw-control-tests -f compose.control-tests.yaml up -d --wait
PYTHON_DOTENV_DISABLED=1 PDW_TEST_CONTROL_MONGO=1 .venv/bin/python -m unittest backend.tests.test_control_bootstrap_mongo -v
```

Only fictional local fixtures are used. This command does not run initial setup on Atlas or B2. A hosted setup command, deployment drain verification, independently saved current epoch tracking, retention/rollover/resource review and primary-unavailable restore exercise remain gates before any activation.

## Primary-independent quarantine planning — November 22

`control_quarantine.quarantine_plan` accepts an encrypted archive, encrypted journal records, their separate keys, explicit source/root and an independently saved expected head. It authenticates both inputs, enforces archive expiry and journal bounds, rejects a missing suffix relative to that head, and uses only the verified journal policy for a **disposable quarantine plan**. It makes no database/network call and never constructs a fresh `captured_at` from an old baseline. The existing online restore entry point still requires a fresh matching current source snapshot; only its suppression transformation is shared internally.

Unresolved workspace deletions suppress archived content/reviews. Unresolved deletion requests retain pending state and the original deadline; an expired deadline suppresses private workspace data. An unresolved cancellation never promotes pending data back to active. An unresolved registration grants no archived identity. An unresolved purge removes private content while preserving the original cutoff and retry identity. An unresolved purge completion keeps purging/provider retry instead of inventing completion. Old sessions, email notices and leases are not replayed. Inputs remain unchanged.

A supplied matching head is not proof that no newer head exists. Therefore every result explicitly reports `history_completeness_verified=false`, `offline_restore_authorized=false`, `primary_database_used=false` and `live_access_enabled=false`. No new hosted restore command or activation path is installed. Stopping/draining every writer and independently establishing current epoch/history completeness remain separate gates; this planner must never be used to bypass them.

Validation after this addition: **373 backend tests discovered, 311 passed, 62 opt-in database cases skipped**. Six pure offline cases cover suppression, pending cancellation/purge uncertainty, exact deadlines, unchanged inputs, archive/key/head rejection and no fabricated freshness. Existing online restore tests still pass. The owner ran the real primary-unavailable quarantine exercise on November 22: **1 test in 0.808 seconds, OK**, bringing the confirmed isolated database total to 24. Owner command:

```sh
cd ~/Documents/Portfolio/purchase-decision-workspace
docker compose -p pdw-control-tests -f compose.control-tests.yaml up -d --wait
PYTHON_DOTENV_DISABLED=1 PDW_TEST_CONTROL_MONGO=1 .venv/bin/python -m unittest backend.tests.test_control_quarantine_mongo -v
```

The exercise creates a random owned **fictional local** source, saves encrypted inputs and the expected head, then removes that source database before planning/restoring. It restores only into another random `pdw_restore_test_<UUID>` database and checks one retained workspace, newer workspace/account suppression, unchanged purge deadlines/retry identity, zero restored sessions/anchors and a non-live quarantine manifest. It removes only its own source/target fixtures. Atlas, B2, Auth0, SMTP and existing workspace databases are not used. Passing this proves source-independent quarantine reconstruction for the fixture, not live disaster-recovery authorization or current off-site completeness.

## Capacity review and activation status — November 22

The review found a paired-record admission issue: a history with only one remaining slot could accept its prepare and local effect, then reject its completion at the hard bound. The coordinator now requires two available record slots before preparing and conservatively reserves a full encrypted outcome record's byte capacity before delivery or source mutation. Two offline boundary tests verify that exhaustion makes no upload, reservation or business mutation. The 1,000-record bound therefore permits at most 499 completed changes per epoch (one baseline plus two records per change), before accounting for earlier byte or version limits. Reaching these bounds blocks changes; it does not automatically compact or rotate anything.

This is a capacity safety fix, not completion of the cost/retention plan. Current history inspection downloads every version for each guarded mutation, so request/transfer usage grows with history length and cannot be treated as a fixed per-change cost. The 90-day epoch validity is not a provider deletion rule. No controls lifecycle rule or rollover has been activated; adding simple object expiry now could remove a still-needed baseline or chain prefix. Retention/rollover must preserve current deletion cutoffs and purge retry restrictions while removing superseded private control copies within the approved schedule. Independent current-epoch tracking, stopped/drained writer verification and a reviewed live activation path also remain incomplete. Do not deploy this as an enabled feature or represent the quarantine drill as full recovery readiness.

## Explicit staged rotation and retention assessment — November 22

`control_rotation.ControlRotation` now implements an explicit operator rotation protocol. It is not automatic scheduling and has not run against real data. Its constructor requires the existing independently saved epoch/root. Preparation requires all writers stopped/drained, authenticates the complete observed old history against the exact ready anchor, rejects unresolved intents, and compares the current projected source policy to the derived history inside a lease-guarded snapshot/majority transaction. It then freezes that anchor as `rotation_pending` and saves one encrypted candidate baseline with a new epoch. All pending/purging deadlines, provider retry state and suppression cutoffs are copied unchanged; queued messages, profiles and workspace data are not added. Old epoch objects remain untouched.

One-attempt delivery is reserved transactionally before uploading. Both old history and the exact independently read new baseline must still agree; source policy is checked again in the fenced transaction before `rotation_staged`. An accepted upload with a lost acknowledgement is inspected without upload retry. Any drift, fork, unresolved old intent, incomplete listing, replaced reservation or lease loss leaves the handover blocked. The unknown rotation phases block private access for all owners via the existing session guard.

The final pin switch is separate: it requires the exact independently saved new epoch/root plus the stopped/drained acknowledgement, rechecks both histories and current source, then atomically installs a ready new anchor. The old predecessor's pins/head/sequence are retained as metadata, without old baseline payload or nested history. This resets the new history to one baseline record, not the account recovery deadlines. It does not edit Render configuration, restart processes, delete objects or authorize offline recovery. After switching, old deployment pins fail closed; matching new deployment pins must be installed before writers restart. A lost response must be resolved by reading the current anchor and independent objects, never by selecting whichever root appears newest. The recorded acknowledgement is still an operator prerequisite, not machine verification of deployment drain.

The existing private `control_operator` command now exposes mutually exclusive `--rotation-prepare`, `--rotation-deliver`, `--rotation-inspect` and `--rotation-switch` modes. Each retains the exact fixed staging application role check, hidden credential prompts, no dotenv/main import, one attempt and redacted status output. The existing `--epoch`/`--root-sha256` arguments refer to OLD independently saved pins throughout handover. Only switch accepts `--new-epoch`/`--new-root-sha256`. Do not run any of these against hosted staging yet: bootstrap, complete operational review and explicit hosted setup remain gated.

`control_retention` is a read-only assessment layer. It warns at baseline age six days, 401 records, six MiB, or unresolved intent. These are early operator attention thresholds, not enforced physical expiry or an enabled scheduler. It reports a minimum inspection request count (authorization, paginated listing and one download per listed version), without promising a fixed cost or a free allowance. Repeated failed requests and additional guard reads cost more. Monitoring/rotation response must be operational before adding expiry; a six-day warning with no scheduled consumer does not provide that assurance.

The **proposed, unapplied** control-prefix rule is `controls/`: hide after 27 days, delete one day after hiding. Validation requires that exact proposal and rejects overlapping broader rules that shorten it or narrower rules needing separate review. It does not replace existing archive/probe rules or claim any object has expired. Backblaze describes hide/delete ages and overlapping-prefix behavior in its [Lifecycle Rules documentation](https://www.backblaze.com/docs/cloud-storage-lifecycle-rules), checked November 22. Actual provider removal and the accelerated fictional archive probe still require independent evidence. No control rule has been saved, so existing daily archive settings are unchanged. Retaining policy in a new baseline is intentional; obsolete encrypted copies must age out separately, and pending provider cleanup must not be relabelled successful merely to remove its retry identity.

Validation: **390 backend tests discovered, 324 passed, 66 opt-in database cases skipped**. New offline tests cover staged switching, immutable policy, uncertain upload inspection, old-history races, incomplete listing, reservation replacement, source drift, operator dispatch/pin checks, retention overlap and warning boundaries. The owner ran the four real Mongo rotation cases on November 22: **4 tests in 1.026 seconds, OK**, bringing confirmed isolated database coverage to 28 distinct cases. Owner command:

```sh
cd ~/Documents/Portfolio/purchase-decision-workspace
docker compose -p pdw-control-tests -f compose.control-tests.yaml up -d --wait
PYTHON_DOTENV_DISABLED=1 PDW_TEST_CONTROL_MONGO=1 .venv/bin/python -m unittest backend.tests.test_control_rotation_mongo -v
```

These use only owned random fictional local databases and encrypted in-memory off-site transport. They verify multi-record compaction and access blocking, accepted-upload inspection without duplicates, source/lease failure before switch, and preserved pending/purging deadlines and suppression markers. No hosted requests, credentials, provider deletion, deployment changes or real uploads occur. Hosted activation remains disabled. Remaining operational work includes initial setup/activation commands, independent current-pin and drain verification, monitored rotation/key-expiry handling, resource-budget enforcement/review and approved/tested provider expiry before live use.

## Separate initial anchor activation and setup command — November 22

`ControlBootstrap.activate` now implements the final **local database anchor** transition from verified `staged` to `ready`. It requires independently saved matching pins and the explicit stopped/drained acknowledgement, repeats exact independent baseline listing/readback, checks the unchanged full setup reservation, and compares current minimal policy in the same lease-guarded snapshot/majority transaction as anchor replacement. It removes the temporary encrypted baseline payload from the ready source anchor. It never changes deployment flags, starts writers, calls Auth0, sends mail, installs expiry or enables live disaster recovery. Its result reports `journal_ready=true`, `configuration_switch_required=true`, `live_access_enabled=false` and `offline_restore_authorized=false`; these distinguish an anchor transition from an actual hosted rollout. A response timeout must be resolved by reading the pinned anchor, not by retrying setup with a new baseline.

The private operator CLI now has separate `--bootstrap-prepare`, `--bootstrap-deliver`, `--bootstrap-inspect` and `--bootstrap-activate` modes. Prepare accepts no epoch/root because it creates them; every following step requires the independently saved setup pins. Each mode needs the stopped/drained acknowledgement. The initial path validates separate complete control key pairs and an encryption key before connecting, fixes the source host/database/application principal and verifies its exact staging `readWrite` role. Only this initial path may construct a setup service before an enabled journal exists; reconcile/rotation still require the configured pinned service. Existing anchors cannot be replaced by initial prepare. Credentials remain hidden prompts and no dotenv/main entry point is loaded. No initial command has been run against Atlas, and no real control key/configuration has been granted to the hosted app.

Validation: **396 backend tests discovered, 328 passed, 68 opt-in database cases skipped**; `git diff --check` passed. New offline checks cover explicit activation, wrong pins/unverified stages, rechecked listing/source, removal of the temporary payload, initial operator credential/role gates and cancellation before secrets/network. The owner ran all five bootstrap Mongo cases on November 22: **5 tests in 1.176 seconds, OK**. Three repeat the previously verified setup cases; two newly verify activation, bringing confirmed distinct control-feature database cases to **30**, not 33. Owner command:

```sh
cd ~/Documents/Portfolio/purchase-decision-workspace
docker compose -p pdw-control-tests -f compose.control-tests.yaml up -d --wait
PYTHON_DOTENV_DISABLED=1 PDW_TEST_CONTROL_MONGO=1 .venv/bin/python -m unittest backend.tests.test_control_bootstrap_mongo -v
```

The two new cases check explicit activation with matching flags/pins and unchanged source data, and rejection on source drift/lease replacement. They do not activate the hosted app. Remaining operational gates include independently verified drain/current pins, monitored rotation/key expiry and resource budgeting, and an approved/verified provider-expiration rollout. The scheduler still does not perform rotation, and the proposed `controls/` expiry rule is still unapplied. Do not start real setup or enable hosted controls merely because these local cases pass.

## Ongoing rotation operating model

The original rotation is an explicit operator handover, requiring stopped/drained writers and independently saved replacement deployment pins. At the proposed six-day age warning, that model would require periodic operator intervention. **The owner chose automatic rotation** to avoid that routine burden. The automatic implementation below adds independent current-pin publication and fenced handover; it does not simply schedule the manual command or assert that all processes have stopped. This choice does not authorize applying expiry rules, uploading real control data or enabling hosted control changes before the deployment/verification gates.

## Automatic rotation and independent current registry — implementation, not deployment

`control_auto.AutomaticRotation` runs under the same global lease and Mongo transaction fence as every guarded lifecycle mutation. Its initial rollout must first stop/drain all legacy writers and install the guarded code; after that, routine rotation serializes supported lifecycle writers without pretending to stop every process. It verifies the independently registered current epoch and exact ready journal, compares minimal current source policy, persists one encrypted replacement candidate and freezes lifecycle changes. It delivers and reads back the exact new baseline, rechecks the sealed predecessor and source policy, publishes the replacement through independent compare-and-set, then atomically readies the new source anchor. Source deletion deadlines, retry identity and suppression cutoffs are copied unchanged. Existing reads and ordinary workspace saves may continue during a verified known automatic handover; lifecycle mutations/new registrations still require a ready fence. Unknown/missing/conflicting registry state blocks private access. Initial setup remains fully blocked until its explicit activation completes.

Normal rotation is due after 24 hours or at 101 journal records. When it is not due, the signed scheduler checks the small registry record and local metadata without downloading B2 history. A restart resumes the existing persisted candidate rather than making a new epoch. Baseline delivery has at most three durable attempts, each using the **identical saved ciphertext/name**; this is separate from business mutations, which are never automatically replayed. Accepted-but-unacknowledged B2 or registry operations are inspected and resumed. Exhausted/uncertain cases remain restrictive and require attention. Registry publication precedes source activation, so the independent current location is not lost merely because Render stops before its final anchor write.

`ops/cloudflare/control-registry.mjs` supplies one SQLite-backed Durable Object holding only the current source identifier, initial trust fingerprints, epoch/generation, predecessor seal and current baseline fingerprint. It contains no workspace content, email, provider identity, B2 key or database password. Both requests and responses have purpose-separated HMAC signatures binding method/path/time/nonce/body/status; requests have a two-minute validity window and four-KiB bounds. The object allows only forward compare-and-set or an exact idempotent repeat: a stale publication cannot revert it. There is no reset/delete endpoint. The initial epoch/root stay fixed in deployment configuration while the independently recorded current epoch advances, so weekly manual pin updates are unnecessary. Removing automatic mode from an already registered anchor fails closed.

The new Wrangler configuration uses a **new, separate Worker**, the existing account ID, SQLite migrations, disabled observability, no preview URLs and both registry enable flags defaulting to `0`. It is prepared but has not been deployed. The signed API requires a public Workers HTTPS origin; unsigned requests cannot read metadata or access the object. `PDW_CONTROL_REGISTRY_ENABLED` permits the service; `PDW_CONTROL_REGISTRY_LIVE_ENABLED` separately gates the live object. Signed fixture routes use a random named object distinct from the live one, so `control_registry --exercise-fixture` can verify real initialization, concurrent publication, idempotence and rollback rejection without initializing the live registry. Fixture objects retain only random fictional fingerprints. Neither flag has been enabled in a real service.

Cloudflare documents SQLite Durable Objects on the [Workers Free plan](https://developers.cloudflare.com/durable-objects/platform/pricing/) and [transactional, strongly consistent storage](https://developers.cloudflare.com/durable-objects/api/sqlite-storage-api/), checked November 22. Its documented Free plan rejects operations beyond its allowance rather than automatically charging a paid allowance. This does not promise unlimited availability or future pricing. The account must remain Free; actual provider runtime behavior still needs the isolated service test before rollout.

`control_automatic_job` is separately opt-in through `PDW_CONTROL_AUTOMATION_ENABLED=1`, alongside journal enablement, `PDW_CONTROL_ROTATION_MODE=automatic`, staging scope and a configured registry origin/signing secret. It is called only after successful authenticated maintenance runs and never during the one-message email test. Healthy completion keeps the existing scheduler monitor eligible for its empty heartbeat. Rotation failure, unknown/near-expiry B2 key metadata or exhausted budget yields attention/failure, preventing a misleading success heartbeat. Existing maintenance mode remains `check`; this extra flag permits journal maintenance, not queued mail, account purge or provider expiration. Key scopes/expiry are checked daily and again after process/configuration changes; approaching 14 days or unknown expiry requires operator attention. Automatic journal rotation does not grant key-administration credentials or automatically renew B2 keys.

Automatic service quotas reserve at most 40 B2 history inspections, 1,500 version-download units, 320 MiB of worst-case inspection bytes and 25 guarded control-change attempts per UTC day. Reservation occurs before transport/effects and rejects exhaustion conservatively; failed attempts are not refunded. Only anonymous daily counters are stored, with a two-day TTL. Per-inspection version/byte limits and streaming deadline checks enforce those reservations; socket timeouts can overrun a deadline for an in-flight read before rejection. Reader/writer authorization and baseline-upload attempts add bounded requests. These are staging safety limits, not proof that the whole B2 account is free: archives, manual exercises, other projects and provider changes must still be considered. Exhaustion is exposed to the existing monitor. Increasing limits or public usage needs another budget review.

The private bootstrap command now accepts `--automatic --registry-origin <public-origin>`. Initial preparation still creates the first baseline with all old writers stopped/drained. Registered activation verifies the baseline/source, publishes the genesis independently and only then readies the source anchor; a lost publication response resumes the same genesis. The new registry signing secret is a separate private 64-hex value shared only by the registry Worker and the backend. The control journal encryption key is also separate from it and from B2 key IDs/application keys. No new real secret has yet been requested, entered or read by the agent.

The registry identifies the current **epoch**, not every within-epoch source revision. Supported recovery must still stop/drain writers, read the entire current authenticated B2 history and restrict unresolved intent, then restore into quarantine without sessions/anchors. Directly reopening an old managed Atlas snapshot as a live app is unsupported, including a rollback within the same epoch. A matching registry entry alone does not grant completeness, recovery authority or permission to expose restored data. Automatic rotation is routine maintenance, not automatic database failover or a live restore.

Local validation: **428 backend tests discovered, 354 passed and 74 opt-in database cases skipped**; **25 Worker tests passed**. Tests cover signed metadata transport, concurrent one-winner publication, rejected rollback, isolated fixture routing, automatic handover/restart/acknowledgement loss, bounded identical-ciphertext retries, preserved deadlines, default-off scheduler behavior, monitor attention, quota admission and protected streaming limits. Real Cloudflare storage is not emulated by the Node contract tests. The owner ran all six new automatic Mongo cases on November 22: **6 tests in 1.489 seconds, OK**, bringing confirmed distinct control-feature database coverage to **36**. Owner command:

```sh
cd ~/Documents/Portfolio/purchase-decision-workspace
docker compose -p pdw-control-tests -f compose.control-tests.yaml up -d --wait
PYTHON_DOTENV_DISABLED=1 PDW_TEST_CONTROL_MONGO=1 .venv/bin/python -m unittest backend.tests.test_control_auto_mongo -v
```

They use the fixed loopback fixture, random owned databases, fictional encrypted histories and a fake independent registry. They cover automatic handover with later mutations/another daily rotation, restart after accepted publication, bounded provider failures, untracked source/registry divergence, initial registered activation, and mixed/concurrent budget counters. No real provider, credential, source database or hosted deployment is touched. Remaining gates: these real database results; read-only implementation review; a disabled new registry deployment and fixture-only real service proof; owner-controlled secrets; approved stopped/drained initial rollout; observed scheduled rotation/alerts; and separately approved/verified provider retention. All hosted enable flags and existing deployed services remain unchanged.

## Next deployment checkpoint: new registry disabled

The automatic database result above satisfies the current real-Mongo gate. The next external step creates only the new `pdw-staging-control-registry` Worker and its SQLite-backed namespace, from `ops/cloudflare/wrangler.control-registry.jsonc`. Both service and live-registry flags are explicitly `0`. The file fixes the existing Cloudflare account ID and a new Worker name; it does not redeploy the maintenance/backup Workers or Render. New namespace creation is not a migration of existing stored app data. Private secrets and fixture/live activation are separate later steps.

First commit the prepared source/tests/docs locally in GitHub Desktop as `Add independent controls and automatic journal rotation`. Do not push/deploy Render yet. `.env`, `.dev.vars`/Wrangler state and dependency caches must remain outside version control; `.env*`, `node_modules/` and `.wrangler/` are already ignored. Wrangler is not installed globally in this workspace. Owner commands use major version 4 through `npx`, disable local dotenv loading, and use browser OAuth with OS-keychain storage and narrowed account/user-read plus Workers-scripts-write scopes:

```sh
cd ~/Documents/Portfolio/purchase-decision-workspace
export CLOUDFLARE_LOAD_DEV_VARS_FROM_DOT_ENV=false
npx wrangler@4 login --use-keyring --scopes account:read user:read workers_scripts:write
npx wrangler@4 deploy --config ops/cloudflare/wrangler.control-registry.jsonc
```

The owner handles OAuth privately. Report only the new public `https://pdw-staging-control-registry.<subdomain>.workers.dev` origin or a redacted error, never login/callback links, credentials or token output. If narrow authorization is insufficient, inspect the exact endpoint/status before considering any additional grant. Login and scope/keychain behavior are described in Cloudflare's [Wrangler general commands](https://developers.cloudflare.com/workers/wrangler/commands/general/); the [maintained scope catalog](https://github.com/cloudflare/workers-sdk/blob/main/packages/workers-auth/src/core/scopes.ts) describes the requested Workers-scripts scope as covering scripts, Durable Objects, subdomains and triggers. Checked November 22. This checkpoint does not authorize enabling the live registry or sending real control data.

The owner reports completing Wrangler authorization. A read-only dashboard inspection showed exactly two deployed Workers, `pdw-staging-backups` and `pdw-staging-maintenance`; the registry was not listed. The account's observed Workers subdomain is `noelmehari05.workers.dev`, so the expected new origin is `https://pdw-staging-control-registry.noelmehari05.workers.dev` **after** successful deployment, not a verified existing service. An agent-side noninteractive deployment attempt stopped at npm resolution (`ENOTFOUND registry.npmjs.org`) before Wrangler started; it did not deploy anything. The command session has ended. Owner Terminal deployment is needed because the agent command environment cannot reach the npm registry. Do not repeat OAuth authorization merely for this network failure. Both prepared registry flags remain `0`.

## Disabled registry deployment receipt and private secret handoff

The owner subsequently deployed successfully with Wrangler **4.166.0**. Receipt: Worker `pdw-staging-control-registry`, public origin `https://pdw-staging-control-registry.noelmehari05.workers.dev`, version `ffc3ecf1-ffc2-4f93-ad01-c57f6d1e2e47`, upload 8.57 KiB/gzip 2.84 KiB, startup 11 ms. The output confirms the `CONTROL_REGISTRY (ControlRegistry)` Durable Object binding and **both enable variables at `"0"`**. This establishes successful disabled deployment, not a working storage contract or live pointer. The source/test/config changes are now committed locally (only this progress document remains modified); no Render deployment is requested at this checkpoint.

Next, the owner generates a new registry HMAC secret privately. This is not the archive/control encryption key or either B2 application key. On the owner's Mac, this copies a fresh exact 64-hex value without printing it:

```sh
python3 -c 'import secrets; print(secrets.token_hex(32), end="")' | pbcopy
```

Paste into the password manager's **password field first, before copying anything else**. Save a separate entry for `https://pdw-staging-control-registry.noelmehari05.workers.dev`, username `pdw-control-registry-signing-v1`. Then run the owner-only hidden-value command:

```sh
CLOUDFLARE_LOAD_DEV_VARS_FROM_DOT_ENV=false npx wrangler@4 secret put PDW_CONTROL_REGISTRY_SECRET --config ops/cloudflare/wrangler.control-registry.jsonc
```

Once the hidden prompt appears, copy the saved password from that new manager entry and paste it. Copying the command itself overwrites the clipboard, so the stored entry is the source for that prompt. The agent must not read the clipboard, password entry, credential file or secret value. Report only that upload succeeded, not the value. Cloudflare documents the masked prompt and immediate secret-version deployment in [Wrangler secret commands](https://developers.cloudflare.com/workers/wrangler/commands/workers/#secret-put), checked November 22. This command only installs the signing secret; both enable flags remain off unless separately changed.

Prepared later fixture-only activation (not yet requested or performed): redeploy the same new Worker with `--var PDW_CONTROL_REGISTRY_ENABLED:1 --var PDW_CONTROL_REGISTRY_LIVE_ENABLED:0`. Its signed fixture contract can then be exercised with `PYTHON_DOTENV_DISABLED=1 .venv/bin/python -m backend.app.control_registry --exercise-fixture --origin https://pdw-staging-control-registry.noelmehari05.workers.dev`; it prompts privately for the saved signing secret and writes only a random fictional metadata object. Real registry activation, backend secret entry and the stopped/drained control rollout remain separate gated steps. No live registry has been initialized and no real control data has been uploaded.

The owner now reports completing private signing-secret generation, password-manager storage and upload. The agent has not read the value. Before the real fixture request, the client was tightened to recognize only a correctly authenticated HTTP 409 with the fixed conflict body as a concurrency/rollback rejection; transport/authentication failures cannot count as successful rejection evidence. Failures expose at most a numeric HTTP status. The 31 targeted registry/automatic-hook/operator tests passed and `git diff --check` passed; this client-only change does not require a new Worker code version.

Next owner commands, one at a time:

```sh
CLOUDFLARE_LOAD_DEV_VARS_FROM_DOT_ENV=false npx wrangler@4 deploy --config ops/cloudflare/wrangler.control-registry.jsonc --var PDW_CONTROL_REGISTRY_ENABLED:1 --var PDW_CONTROL_REGISTRY_LIVE_ENABLED:0
```

Wrangler may mask command-line variable values as `"(hidden)"`. Confirm the deployed plaintext values in Cloudflare's Worker Settings instead: service enable `1` and **live enable `0`**, then run:

```sh
PYTHON_DOTENV_DISABLED=1 .venv/bin/python -m backend.app.control_registry --exercise-fixture --origin https://pdw-staging-control-registry.noelmehari05.workers.dev
```

Type `TEST REGISTRY FIXTURE`; privately paste the password saved as `pdw-control-registry-signing-v1` when prompted. Share only the final boolean summary or static error/HTTP status. This enables only authenticated fictional routes and writes one random fixture object, not the live registry or any app/source record. Secrets remain outside command arguments/output and are retained across Worker deployments. This activation/test has been prepared but no result has yet been received. Existing Render, maintenance and backup Worker settings are unchanged.

The owner deployed version `83ff3fb5-e38c-4a5a-8061-0e6ac3bbb32a` with the fixture-only overrides. Wrangler 4.166.0 masked both command-line values in its summary. Read-only Cloudflare dashboard verification on November 22 confirmed that version is 100% Ready and its Production Settings show `PDW_CONTROL_REGISTRY_ENABLED = 1`, `PDW_CONTROL_REGISTRY_LIVE_ENABLED = 0`, and the signing secret stored encrypted. No browser settings were changed and no secret was revealed.

The owner then returned the real fixture result: `fixture_scope=true`, `initialization_verified=true`, `forward_publication_verified=true`, `concurrent_publication_verified=true`, `rollback_rejected=true`, `live_registry_written=false`, `source_database_used=false`. This satisfies the fixture-only Cloudflare contract gate. It does not initialize the live registry, upload real controls, prove recovery completeness or enable the backend. Remaining rollout work includes implementation review, a separately saved control-journal encryption key, owner-controlled backend configuration, verified stopped/drained legacy writers, initial baseline delivery/readback and registered activation, followed by observed scheduled rotation/alerts and separately approved retention.

## Post-fixture rollout preparation

Reviewed the bootstrap/operator sequence, automatic handover, transaction lease fencing, deployment pin checks, lifecycle integration and daily budget admission on November 22. This is a focused implementation review, not proof of hosted activation or a completed recovery drill. A fresh offline regression run discovered **429 backend tests: 355 passed, 74 opt-in database cases skipped**. The real database evidence above remains the owner-run evidence; those cases were not rerun by the agent. All **7 registry Worker tests passed**. No hosted settings or source records were changed during this review.

Prepare the remaining private material before scheduling downtime: a new, distinct control-journal AES key saved under `pdw-control-journal-encryption-v1`, the existing separate control writer/reader credentials, the saved registry signing secret and the existing staging application database password. Do not reuse the archive encryption key or registry signing secret as the new journal key. Generate it privately with:

```sh
python3 -c 'import secrets; print(secrets.token_hex(32), end="")' | pbcopy
```

Paste directly into a separate password-manager entry's password field before copying any other text. The key is not entered into chat, source files or shell arguments. Store it as `pdw-control-journal-encryption-v1` with the backend origin as its website. Report only that it was saved. The owner subsequently confirmed it is ready; the agent has not requested or read this key.

The subsequent rollout must be staged: commit the latest reviewed source and deploy it with live controls still disabled; verify how Render writers and signed maintenance can be stopped and drained; confirm local/other writers are stopped; then perform the separately confirmed initial prepare/deliver/readback/registered activation. Keep writers stopped through that whole sequence and independently preserve the generated genesis epoch/root. Install matching backend credentials and fixed genesis pins before restarting. A staged anchor fails closed and flag removal is not a rollback procedure. Do not issue bootstrap commands merely because a deployment is Live, or enable the live registry while private material/drain steps are still incomplete. Exact provider controls and activation actions need inspection before that step. Retention changes and any destructive recovery are separate operations.

Read-only Render inspection after the key-storage confirmation showed the last successfully deployed commit is still `c0241c172a31b1189a853a625f9424bca1869930` and no `PDW_CONTROL_` environment variable names are present. Local commit `b993e1e` contains the automatic-control implementation; the client conflict-classification correction, its test and this progress document remain modified. Next owner step: commit these remaining three files as `Verify independent registry conflict handling`, push origin (including the preceding local implementation commit), and deploy the latest commit on Render. Leave control flags absent/default-off, Cloudflare registry live flag at `0`, and existing backup/maintenance settings unchanged. Do not enter the new journal key yet. No Render settings or deployments were changed by the agent at this checkpoint.

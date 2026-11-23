# Daily encrypted staging backups: deployment preparation

Status, November 21, 2026 (America/Los_Angeles): backend commit `c0241c1` is Live on Render. The owner saved the six backup settings, then enabled `PDW_BACKUP_ENABLED=1` and redeployed. Cloudflare's independent schedule flag is deployed as `1`. A real scheduled invocation at 20:56 PST reported `status=ok`, `uploaded=true`, `writer_rotation_due=false`, and `monitor=accepted`. The separate Healthchecks monitor independently showed Up with a recent ping. The temporary once-per-minute test cron was removed; a fresh settings reload confirmed only the daily 03:00 UTC cron remains. Public production and preview URLs remain disabled. The monitor has a one-day period, two-hour grace and owner email notifications. One manual staging upload and isolated downloaded restore passed previously; the owner has now also verified the scheduled archive's downloaded isolated restore with fresh controls, one visible workspace, zero restored sessions and disposable-target cleanup. The owner also confirmed both Down and recovery emails during the explicitly synthetic alert drill recorded below. Existing account-maintenance scheduling remains check-only and unchanged. The last fictional retention probe check showed one upload version and no hide markers; no later expiration result has been verified.

## Prepared behavior

- A separate cron-only Worker, `pdw-staging-backups`, calls `POST /api/v1/backups/run` once daily using an independent HMAC signing secret. Proposed cron `0 3 * * *` means 03:00 UTC daily. Its public handler always returns 404, workers.dev/previews are disabled, and its default schedule flag is 0. It is distinct from the existing minute-by-minute maintenance Worker.
- The API rejects disabled/local, unsigned, browser-origin, stale and replayed calls before backup work. Signatures bind the exact backup path. Its signing secret must differ from both the encryption key and maintenance signing secret. Request bodies cannot select a mode or change the source/target.
- A fenced `backup` lease serializes uploads. A unique UTC-date status record is inserted before capture/upload, so concurrent and repeated calls cannot upload twice that day. A failure or ambiguous upload is not automatically retried on the same date; inspect private status/B2 before deciding how to recover it. The lease is separate from account maintenance, and release is owner-fenced.
- Source capture uses the dedicated read-only staging principal and verified snapshot-session mechanism. Only the four allowlisted collections are encrypted with the saved recovery key. B2 writer authorization requires the exact bucket/prefix and only `listBuckets`/`writeFiles`. No source data is changed. There is no restore, email or deletion code in the job.
- Private `system_status/backup_run_YYYY-MM-DD` records contain attempt times, safe phase/status, encrypted object name/size/fingerprint and writer-expiry diagnostics. They do not contain archive bodies, identities, passwords, tokens or the encryption key. Transport errors never return raw provider messages.
- Only a fresh acknowledged upload with a writer key valid for at least 14 more days yields a healthy result. Busy, duplicate, disabled, failed and rotation-needed results cannot send a backup heartbeat. Near-expiry uploads continue, but the independent monitor is intentionally not refreshed so the operator can rotate the credential.
- The new Worker requires a distinct Healthchecks ping URL before it attempts any upload. It sends only an empty completion POST to the validated hc-ping.com URL, never app records or credentials. Proposed monitor: `PDW staging daily backups`, period 24 hours, grace 2 hours, owner email alerts. The existing minute scheduler monitor must not be reused for this signal.

The Worker wakes Render before signing. Health wake timeout is 75 seconds, backup request timeout 150 seconds, and monitor timeout 10 seconds. These are transport bounds, not proof of successful operation on the free instance; verify actual runtime/CPU/memory after deployment. Source capture has a 35-second operation budget and the 32-MiB archive ceiling. It is an in-memory small-staging implementation, not a streaming full-cluster backup.

## Required configuration

Keep all newly added backup enable flags at **0** until the deployment and monitor are reviewed. Preserve unrelated environment settings, including `PDW_MAINTENANCE_MODE=check`.

Render:

| Variable | Value |
| --- | --- |
| `PDW_BACKUP_ENABLED` | `0` during preparation; owner changed to `1` and redeployed after review |
| `PDW_BACKUP_ENCRYPTION_KEY` | Saved 64-character recovery key, entered privately |
| `PDW_BACKUP_MONGO_PASSWORD` | Original password for `pdw_staging_backup`, not an encoded URI |
| `PDW_BACKUP_WRITER_KEY_ID` | Custom `pdw-staging-archive-writer` keyID |
| `PDW_BACKUP_WRITER_APPLICATION_KEY` | That writer's full applicationKey |
| `PDW_BACKUP_SIGNING_SECRET` | New separate 64-character random hex secret |

Do not install the B2 Master credential in Render. The reader key is not needed by this upload-only job. All secret entry/save steps are owner actions; never paste values into chat or repository files. The owner should preserve the new signing secret separately in their password manager when generating it, then enter the identical signing value in Render and the new Worker.

New Cloudflare Worker only:

| Variable | Value |
| --- | --- |
| `PDW_API_ORIGIN` | `https://purchase-decision-workspace.onrender.com` |
| `PDW_BACKUP_SCHEDULE_ENABLED` | `0` during preparation; deployed as `1` after owner activation approval |
| `PDW_BACKUP_SIGNING_SECRET` | Encrypted secret, same independent signing value as Render |
| `PDW_BACKUP_MONITOR_PING_URL` | Encrypted secret copied privately from the new daily monitor |

Source/config: `ops/cloudflare/backup-worker.mjs`, `ops/cloudflare/wrangler.backup.jsonc`. The backend, enabled Worker and separate monitor are provisioned. The repository Worker config deliberately retains its safe default flag `0`; the hosted flag was separately activated after owner review. Cloudflare secret names and encrypted storage were verified without reading their values. No frontend deployment is needed for these changes.

## Checks and activation sequence

Local Python checks cover job configuration, claims, busy/repeated attempts, safe failures, lease release, writer expiry, replay protection, exact route signatures, independent flags/secrets and rejection of secret reuse. Existing maintenance checks continue to pass. All 18 Worker tests pass, including the 12 existing maintenance tests and six new backup tests. The owner ran the following command on November 20: all 26 tests passed in 0.349 seconds, with no skips, including the real MongoDB backup concurrency, scheduler lease and replay-guard cases:

```sh
cd ~/Documents/Portfolio/purchase-decision-workspace
docker compose up -d mongodb
PDW_TEST_MONGO_URI=mongodb://127.0.0.1:27017 .venv/bin/python -m unittest backend.tests.test_backup_job backend.tests.test_maintenance_trigger -v
```

It creates only random disposable local fixtures, with fake capture/upload calls. It does not use Atlas or real credentials. Docker can now stop. The observed result proves one upload under simultaneous callers, no same-day automatic retry, and preserved lease/replay guards. Hosted activation and the first real scheduled acknowledged upload plus independent heartbeat are now verified. The scheduled archive was subsequently inspected in B2, its safe receipt/checksum read from Atlas, and its isolated downloaded restore verified by the owner. Remaining rollout checks: verify normal daily recurrence; assess runtime/resource headroom. Cloudflare's editor scheduled-test button was unavailable, so a temporary minute cron exercised the deployed Worker. The first event arrived after propagation; the test cron was then removed and its removal persisted after reload. Already-propagated minute events may briefly continue, but the UTC-date claim prevents another upload that day.

## Remaining recovery and retention requirements

The current restore drill obtains fresh deletion controls from live Atlas. Independent durable control preservation remains unfinished, so recovery from complete Atlas loss is not proven. The minimal encrypted checkpoint foundation and its pending read-only capture proof are tracked in [independent control setup](independent-controls-setup.md). A checkpoint alone is not complete latest-state evidence. All restores remain quarantined and fail closed without fresh matching controls; this job does not enable automatic recovery or reopen app access.

The archive lifecycle rule and accelerated fictional probe are documented in [backup-restore-setup.md](backup-restore-setup.md). The upload heartbeat does not audit actual expiration or every archive version; retention and overdue-version alerts still need separate verification. The 90-day writer key needs rotation before expiry, with corresponding monitor verification. These remaining items must not be reported as complete when daily uploads first work.

## Alert drill preparation correction — November 21

The owner authorized a daily-monitor alert drill. The monitor was Up with its genuine 20:56 Pacific upload ping. Changing the period/grace to one minute each caused an immediate Up-to-Down history entry at 21:42, but no email dispatch was observed. Healthchecks upstream `hc/front/views.py:update_timeout` explicitly marks such schedule-induced flips processed without alerting. The original expectation that restoring the deadline would recover based on the old ping was also incorrect: a stored Down status persists until a success signal. The normal one-day period and two-hour grace were restored and verified, email integration remained ON, and app/backup scheduling was unchanged. At that intermediate point the monitor remained Down from the synthetic deadline change; this was not evidence that the actual backup failed. The corrected drill below supersedes that temporary state.

The owner subsequently approved the corrected explicitly synthetic manual-ping drill, conditional on restoring monitoring. At 21:46 Pacific an authorized browser Ping Now action returned the monitor to Up. Its period/grace were then set to one minute each while the last test ping was still recent. A natural timeout produced a new Up-to-Down transition at 21:48. The owner confirmed receipt of the new Down email. The normal one-day period and two-hour grace were restored, then a second authorized browser Ping Now action recovered the monitor to Up at approximately 21:49. Reloaded settings confirmed Up, period one day, grace two hours, and owner email integration ON. The owner then confirmed recovery email receipt as well: both Down and recovery messages reached the inbox during this drill. No app data, backup schedule, backup status claims, alert integration or credentials were changed. No upload was run. The two manual pings are alert-drill evidence only, never fresh backup completions. The genuine 20:56 backup completion remains separately verified. Source inspected: https://github.com/healthchecks/healthchecks/blob/master/hc/front/views.py .

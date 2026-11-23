# Operator checklist

Updated November 23, 2026. Applies to the current controlled-staging deployment. Start with [project checkpoints](project-checkpoints.md) for verified outcomes and [independent controls](independent-controls-setup.md) for dated configuration and recovery evidence.

## Routine checks

| Check | Healthy evidence | If it needs attention |
| --- | --- | --- |
| Application | Render is Live; API health checks succeed; an approved account can sign in and reopen saved work. | Check the latest deployed commit and startup logs. A working static frontend alone does not establish backend/database health. |
| Check-only scheduler | The scheduler Healthchecks monitor is Up with recent pings. Its configured period is 1 minute with 5 minutes grace. | Inspect the Cloudflare scheduled invocation and safe Render diagnostics. Keep maintenance in check mode during this rollout. |
| Daily archives | The separate backup monitor is Up; a recent acknowledged archive has a recorded object name and SHA-256. Its period is 24 hours with 2 hours grace. | Inspect the dated backup attempt and B2 listing. A failed/ambiguous attempt may already have uploaded; do not reset the date marker or repeatedly upload. |
| Control journal | Signed registry inspection authenticates the current epoch and full listed history; no unresolved intent is present. | Keep restrictive access in place and inspect the source anchor/history before reconciliation. Do not remove the feature flag to bypass an uncertain state. |
| Automatic rotation | After its 24-hour interval or configured record threshold, a new generation is independently registered and its baseline preserves current controls. | Check scheduler results, source anchor phase, B2 scope/expiry and budget attention. An Up heartbeat before rotation is due is not proof that rotation occurred. |
| Expiration | Complete version listings demonstrate removal after the applicable rule has processed. | Distinguish a hidden version from a removed version. Preserve the test evidence and investigate the provider; manual deletion does not prove automatic expiry. |

The initial live journal's rotation is still awaiting observation. The accelerated archive probe has not expired despite the matching saved rule. Do not mark either checkpoint complete from configuration alone.

## When an alert arrives

1. Identify whether it is the minute scheduler or daily backup monitor, and whether an intentional outage is in progress.
2. Check Render health and the relevant Cloudflare scheduled invocation. Review only safe status fields; do not copy secrets, full request headers or raw provider error bodies into issues.
3. Confirm the deployed settings and code are the intended versions. Repository Worker configs retain safe disabled defaults, so an unqualified redeploy can disable a separately activated schedule or registry route. Preserve reviewed flags and encrypted bindings.
4. For an ambiguous journal operation, inspect before retrying. A prepare, upload or registry publication may have succeeded even when its response was lost. Use the documented reconciliation/resume path; do not replay account/workspace mutations or replace an existing baseline.
5. After correction, verify a fresh successful check and independent recovery signal. A process restart by itself does not close the incident.

Failure and recovery emails have been demonstrated for the scheduler and backup monitors. The automatic-control failure classification is covered by tests; a real first rotation and its operational evidence remain pending. Neither monitor substitutes for a full application/user-journey check.

## Credentials and deployment changes

- Keep archive encryption, control-journal encryption, registry signing and scheduler signing keys distinct. Preserve the encryption keys independently of the storage provider.
- Archive and control reader/writer pairs have different prefixes and capabilities. Use the exact purpose-specific pair named by each command. B2 Master credentials do not belong in Render or routine recovery commands.
- Record actual key expiration dates privately. The initial B2 pairs were provisioned for 90 days; automated jobs flag unknown expiry or less than 14 days remaining. That warning does not rotate the key for you. Renew before expiration and re-verify exact scopes and healthy scheduled checks.
- Keep fixed genesis identifiers with the key-custody notes. Automatic epoch changes do not require replacing those fixed deployment identifiers with an unreviewed current root.
- Never roll back to a backend release that predates the journal integration as a shortcut around a blocked journal. Stop writers and review a recovery plan first.
- Keep `PDW_MAINTENANCE_MODE=check` during the current rollout. Sending queued lifecycle mail, irreversible account cleanup, retention-rule changes and broader public access require their own reviewed activation and evidence.

## Recovery procedure boundary

1. Decide whether this is accidental data loss, a planned drill or a deliberate deletion. Deliberately deleted workspaces must remain suppressed, and account recovery deadlines must not be extended by restoring an older archive.
2. For a live recovery incident, stop and drain all writers before establishing a recovery boundary. A matching registry and an authenticated history alone do not prove that no later acknowledged control exists.
3. Select an unexpired archive with an independently recorded SHA-256. Use the separately preserved registry/control evidence and reject missing, conflicting or unresolved permissive state. Do not refresh old timestamps to pass a freshness check.
4. Restore first into a new isolated quarantine. Verify source identity, ownership, revisions, reviews, current suppression, deadlines and exclusion of sessions/source control anchors. Never restore over the live database to test a backup.
5. Keep recovered data inaccessible until the required completeness and reopening review is satisfied. The current primary-independent drill intentionally reports `history_completeness_verified=false`, `offline_restore_authorized=false` and `live_access_enabled=false` even when the local restore succeeds.

The tested owner-run commands and exact evidence are in [independent-control setup](independent-controls-setup.md). `control_inspect` reads off-site metadata only; `control_recovery` downloads off-site inputs and creates/removes only its owned local test database. Neither requires a database password or grants live recovery authority. Docker is needed only for the local restore exercise and can be stopped afterward.

## Closeout record

For each change or incident, record the date, affected component, observed trigger, action, verification and remaining limit. Keep detailed evidence in the relevant setup guide and update [project checkpoints](project-checkpoints.md) when status changes. Do not include credentials, private login/reset links or decrypted account contents.

Pending closeout: observe real rotation; resolve expiration behavior; review controls-prefix retention separately; complete key-renewal dates and the broader usability/accessibility/dependency and lifecycle-service release checks. No paid upgrade, automatic live restore or general production-readiness claim is part of this checklist.

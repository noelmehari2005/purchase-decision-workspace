# Project checkpoints

Last updated: **November 23, 2026**. This is the short project overview for reviewers and developers. Detailed guides retain dated setup history; use this page to orient yourself before reading them.

## Current scope

Purchase Decision Workspace helps users assess a current laptop, compare alternatives against explicit needs, and explore a savings plan. It supports manual entry, reviewed Icecat imports, saved workspaces and historical reviews. The hosted app is **controlled staging with approved testers and fictional financial data**. Public-release verification is still in progress.

## System at a glance

```mermaid
flowchart LR
    UI[React / TypeScript on GitHub Pages] --> API[FastAPI on Render]
    UI --> Auth[Auth0]
    API --> DB[MongoDB Atlas]
    Cron[Cloudflare scheduled Workers] --> API
    API --> B2[Encrypted archives and control journal in B2]
    API --> Registry[Signed epoch registry / Cloudflare Durable Object]
    Cron --> Monitor[Healthchecks alerts]
```

Docker supplies disposable local databases for development and recovery exercises. Hosted operation does not require the developer's laptop or Docker to stay running.

## Key checkpoints and evidence

| Checkpoint | Recorded outcome | Evidence |
| --- | --- | --- |
| Manual decision journey and persistence | Implemented needs assessment, comparisons, savings scenarios, revisioned workspaces and historical reviews. | [Manual flow](implementation-milestone-1.md), [persistence/history](implementation-milestone-2.md) |
| Hosted authentication and ownership | Owner-tested approved/verified accounts, password-reset revocation and idle expiry. The latest disposable-account session and revision 2 survived refresh. | [Hosted account checks](hosted-account-checks.md), [latest rollout evidence](independent-controls-setup.md) |
| Specification imports | Icecat review/import flow implemented and exercised in staging; manual completion remains available. Broad catalog coverage is not established. | [Import milestone](implementation-milestone-4.md) |
| Frontend dependency review | Prior picomatch advisory withdrawn upstream. Owner's November 23 npm audit reported zero vulnerabilities; 35 frontend tests and production build passed. No package change was needed. | [Dated dependency review](dependency-review-2026-11-17.md) |
| Backend dependency review | All 25 installed versions match the lockfile; no broken requirements. Owner-run pip-audit 2.10.1 reported no known vulnerabilities on November 23. | [Backend dependency review](backend-dependency-review-2026-11-23.md) |
| Unsaved-change protection | Added local reload/leave warnings for actual edits in both account states, plus sign-out/workspace-switch confirmation. 39 frontend tests and build pass; isolated browser verification and frontend publication pending. | [Behavior and limits](unsaved-changes.md) |
| Export and deletion | Saved-data export and account recovery implemented. Latest live test saved, updated and explicitly deleted one fictional workspace, which stayed absent after refresh. | [Export](implementation-milestone-5.md), [lifecycle](implementation-milestone-6.md), [journal rollout](independent-controls-setup.md) |
| Scheduled checks and alerts | Signed external scheduling and independent Down/recovery email drills verified. Hosted maintenance remains **check-only**. | [Maintenance setup](scheduled-maintenance-setup.md), [backup scheduling](scheduled-backups-setup.md) |
| Hosted email transport | A labeled backend test email reached the owner's inbox. Arbitrary-recipient lifecycle notices and automatic account cleanup remain separate verification work. | [Email test and limits](scheduled-maintenance-setup.md) |
| Encrypted off-site backups | Actual staging archives uploaded, daily scheduling observed and downloaded restores verified. | [Backup/restore evidence](backup-restore-setup.md), [daily backup setup](scheduled-backups-setup.md) |
| Independent deletion controls | Live journal activated. Independent inspection authenticated a baseline plus deletion prepare/commit: 3 records, 1 suppression marker, no unresolved intent. | [Independent controls](independent-controls-setup.md) |
| Primary-independent recovery drill | Actual archive and journal restored into disposable local quarantine without Atlas access: 1 visible workspace, 1 suppression marker, 0 old sessions. Target removed afterward. | [Recovery result and procedure](independent-controls-setup.md) |
| Automatic journal rotation | Implemented, locally tested and enabled in hosting. At the last inspection generation remained 0; the first real scheduled rotation still needs observation. | [Rotation implementation and rollout](independent-controls-setup.md) |
| Backup expiration | Archive rules configured. Accelerated fictional probe still has an upload version and no hide marker despite the matching saved rule. Cause under investigation; expiration is **unverified**. Controls-prefix retention is not yet installed. | [Expiration probe](backup-restore-setup.md), [latest investigation](independent-controls-setup.md) |

## Recovery and deletion policy

- An unexpired archive provides a possible recovery source for accidental loss or a server failure, subject to its contents and current controls.
- An intentional workspace deletion must survive recovery from an older archive. The independent journal preserves suppression markers and lifecycle intent so recovery does not resurrect deleted data.
- Account recovery follows the implemented 30-day recovery policy. Hosted queued notices and irreversible account-cleanup processing have not been enabled; operational deletion/retention guarantees remain open.
- A successful drill restores into an isolated quarantine. Journal integrity, an observed head and a successful restore do not independently prove that no later change exists or authorize reopening recovered data to users.

These boundaries are enforced and tested separately. See the [calculation/lifecycle contract](calculations-and-lifecycle.md) and [independent-control design and limits](independent-controls-setup.md).

## Verification snapshot

The latest backend regression discovered **442 tests: 368 passed and 74 opt-in database cases skipped**. Separate owner-run database checks and actual hosted/off-site exercises are recorded in the linked evidence. Skipped cases are not counted as passes. Test counts describe that dated run, not a continuously verified guarantee.

The latest recovery tooling's targeted suite passed 26 tests. It covers newer-deletion suppression, pinned journal checks, rejection of hosted/existing/unowned restore targets, owned cleanup and redacted failure output. The owner then ran the actual off-site quarantine drill successfully. No production recovery or physical media-erasure claim follows from these results.

On November 23 all 35 frontend tests and the production build passed. The owner reported a fresh npm audit with zero vulnerabilities, and the earlier specific advisory was independently confirmed withdrawn. The separate owner-run pip-audit 2.10.1 scan of the pinned backend requirements also reported no known vulnerabilities. These dated dependency checks do not replace broader application-security assessment; distribution hashes remain a reproducibility improvement.

## Remaining checkpoints

1. Observe a real automatic epoch rotation, verify preserved controls and confirm alert behavior for operational failures.
2. Resolve the probe-expiration investigation, separately review/approve controls-prefix retention, and collect actual version-removal evidence.
3. Follow the [operator checklist](operator-checklist.md) for credential renewal, failed/ambiguous jobs and reviewed recovery; fill actual renewal dates privately and verify the remaining operating gates. Keep credentials in the password manager and provider secret stores.
4. Continue the [account accessibility checkpoint](account-accessibility-checks.md) (initial keyboard pass found and corrected recovery-error focus loss locally; remaining coverage is recorded there), then complete the broader release review: independent usability, remaining accessibility checks, notification-recipient coverage and account-cleanup verification before expanding the deployment's promises or audience. Refresh dependency audits again when dependencies change or before a later release.

## Where to continue reading

- **Run locally:** [development guide](development.md).
- **Understand design:** [architecture](architecture.md), [data/API](data-and-api.md), [requirements](requirements.md).
- **Operate or troubleshoot:** [operator checklist](operator-checklist.md), [scheduled maintenance](scheduled-maintenance-setup.md), [scheduled backups](scheduled-backups-setup.md), [independent controls](independent-controls-setup.md).
- **Trace decisions and contributions:** [decision log](decisions-and-backlog.md), [human/AI contribution process](process.md), [verification mapping](verification.md).

Secrets, login/reset links and decrypted account contents do not belong in these documents. Older milestone notes describe what was true when that work was recorded; later evidence may supersede their status paragraphs.

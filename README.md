# Purchase Decision Workspace

A purchase decision and planning application, beginning with laptops for programming. Help users assess their current laptop, compare replacements against their needs, and explore a purchase plan they control.

**Status, November 23, 2026: controlled staging deployed; release verification in progress.** The app supports laptop assessment, reviewed Icecat imports, comparison, savings plans, private revisioned workspaces, historical reviews and JSON export. Hosted sign-in, persistence, encrypted backups, independent deletion controls and an isolated off-site recovery drill have been exercised. Scheduled account maintenance remains check-only; first real journal rotation, expiration evidence and broader release checks remain open.

**For employers and developers:** start with the [project checkpoints](docs/project-checkpoints.md) for the system diagram, verified outcomes, recovery/deletion boundaries and remaining work. Follow its evidence links for detailed implementation and operational records.

For routine checks, incident handling and key renewal, use the [operator checklist](docs/operator-checklist.md).

Start with the [local development guide](docs/development.md), then review [milestone 1 evidence](docs/implementation-evidence.md) and [saved-workspace evidence and limitations](docs/implementation-milestone-2.md).

## Design package

Read in this order:

1. [Product brief and Alex's journey](docs/product.md)
2. [Requirements and acceptance criteria](docs/requirements.md)
3. [Architecture and change scenarios](docs/architecture.md)
4. [Data model and API contract draft](docs/data-and-api.md)
5. [Calculation rules and account lifecycle](docs/calculations-and-lifecycle.md)
6. [Verification and traceability](docs/verification.md)
7. [Decision log and future backlog](docs/decisions-and-backlog.md)
8. [Research evidence and unresolved issues](docs/research-and-open-questions.md)
9. [Development and human/AI contribution process](docs/process.md)

Implemented slices: [manual flow](docs/implementation-milestone-1.md) and [local persistence/history](docs/implementation-milestone-2.md)

The [wireframe sources](docs/wireframes/README.md) preserve the interactive design previews discussed during planning. They use fictional data and are not production frontend code.

## Working stack

- React + TypeScript frontend.
- Python + FastAPI backend with REST APIs.
- MongoDB for application records.
- Docker Compose for local development and disposable database/recovery checks.
- Auth0 email/password authentication with verified, approved tester access in staging.
- Open Icecat for API-first specification imports, with manual completion for missing or unavailable information.

Controlled staging uses GitHub Pages for the frontend, Render for FastAPI, Atlas for MongoDB, Cloudflare for scheduling and the signed epoch registry, B2 for encrypted backup/control objects, and Healthchecks for independent alerts. Server-derived account ownership separates saved workspaces. An explicit legacy local mode retains fictional development records separately and never becomes a fallback on authentication failure. Dependency locks and automated tests are included. See [project checkpoints](docs/project-checkpoints.md) for current evidence and service limits; free-plan use is not a guarantee of future pricing or production readiness.

## Provider clarification and remaining work

Start with the open-issues table in [research and unresolved issues](docs/research-and-open-questions.md). On November 12, the user supplied an Icecat reply permitting private/historical storage, normalization/corrections, and JSON export of Open Icecat content. This resolves the principal data-use questions for those described uses; attribution, provenance, freshness labeling, and coverage checks remain implementation requirements. No professional financial validation or production readiness is claimed.

Design baseline consolidated November 11, 2026; first implementation verified November 12. The design package also describes intended v1 and future work, which should not be mistaken for functionality already delivered. Older accepted decisions retain their recorded status.

# Process, learning, and contribution evidence

## Current phase

Updated November 23, 2026: controlled staging is deployed, and operational verification is in progress. The [project checkpoints](project-checkpoints.md) summarize current implementation, hosted evidence and unfinished release work. The first local milestone was authorized November 12; earlier milestone documents preserve dated decisions and checks rather than the latest deployment state. The HTML fragments preserve earlier design previews.

## Human and AI contributions

- **Human:** Established the practical purchase-planning concept and learning goals; chose electronics/appliances then laptops; insisted on current-device assessment, user control, unknown answers, broad expense categories, spending scenarios, future role profiles/catalog, link-assisted import, email/password, extensibility, and deletion recovery. Reviewed and steered wireframes, selected Icecat, created/verified its account, and created/moved the GitHub repository. Chose the free-service constraint and automatic journal rotation; approved external activation/deletion steps; privately managed provider accounts, passwords and keys; committed/published changes and ran the real database and recovery commands when the agent's environment could not access Docker or provider tooling.
- **AI:** Proposed scoped journeys, comparison states, modular architecture, candidate/evidence contracts, calculations, research and tradeoffs; authored fictional interactive previews; performed authorized provider/UI inspections; consolidated the design and evidence documents; implemented authorized application and operational tooling with automated tests and browser checks. Prepared bounded owner-run commands, investigated deployment failures and recorded outcomes and limits. The code and documentation are AI-assisted; passing tests or owner-executed commands do not establish unaided authorship, independent review or production certification.
- **Corrections:** Initially inferred that missing detailed specs plus an upgrade banner implied access trouble. Later observation showed specs and API responses; that inference was withdrawn. Source/version records must preserve this limitation rather than convert early assumptions into facts.
- **Not established:** Independent professional financial review, legal validation, independent usability testing, measured extraction accuracy, broad API coverage or general production readiness. Controlled-staging deployment evidence is recorded separately in the checkpoints and setup guides.

## Development sequence after authorization

1. Create local project structure and development configuration inside this repository only.
2. Implement pure calculation and assessment behavior with meaningful boundary tests.
3. Add persistence/API with ownership, revision, and snapshot-consistency checks.
4. Connect the frontend to a complete manual-entry journey.
5. Add the Icecat adapter/review flow after resolving its data lifecycle.
6. Integrate email/password and account lifecycle; test deletion/restore and private data handling.
7. Validate the complete journey and accessibility; iterate from observed user feedback.
8. Decide hosting/budget and perform deployment only when separately authorized.

The sequence above records the development approach; implementation has progressed through persistence, authentication, imports, lifecycle behavior and controlled hosting. Operational recovery/retention verification and broader release checks remain open. Slice work so the user can understand and demonstrate each result. Explain unfamiliar concepts in the context of the requirement they serve.

## Evidence for each meaningful change

Record the problem, requirement IDs, alternatives/tradeoff, human choices, AI contribution, implementation references, verification performed, results, and limitations. Update the decision log when behavior changes. Keep selected prompt excerpts only when they illuminate reasoning; do not dump private transcripts or credentials.

Git commits support history but do not replace this evidence. A concise portfolio case study should eventually show the journey from requirement to design, implementation, and demonstrated behavior. Do not label AI-generated code as unaided work or claim checks that were not run.

## Review gates

- Product decisions already accepted remain accepted unless explicitly revised.
- The six product defaults, including date/session conventions, are now approved. Technical contracts and operating guarantees still require specification/verification; do not request the same product approval again.
- Implement Open Icecat attribution/provenance and the November 12 provider clarification for the described storage/export uses. Re-evaluate permissions for new sources or uses.
- Keep hosting costs, credentials, migrations, and publishing reviewable before executing consequential external actions.

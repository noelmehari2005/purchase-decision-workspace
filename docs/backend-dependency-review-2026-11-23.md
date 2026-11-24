# Backend dependency review — November 23, 2026

Status: installed dependency consistency and owner-run known-vulnerability audit completed November 23, 2026. **pip-audit 2.10.1 reported No known vulnerabilities found** for the pinned backend requirements. The frontend's separate current audit is recorded in [its review](dependency-review-2026-11-17.md).

## Scope and completed checks

The audit target is the fully version-pinned `backend/requirements.lock.txt` used by Render's build command. The app's local virtual environment reports **No broken requirements found** from `python -m pip check`. All **25 installed package versions match the 25 lockfile pins**, with no mismatches. These checks detect version/compatibility mismatches; they do not query vulnerability advisories.

The latest full backend test run recorded elsewhere discovered 442 tests: 368 passed and 74 opt-in database cases skipped. Tests do not substitute for a current advisory scan. The earlier November 13 clean pip-audit result is historical evidence, not a fresh check of this lockfile.

The agent created a separate temporary audit virtual environment. Its initial installation attempt failed with no matching distribution available in the agent execution environment. The owner then installed pip-audit from the official PyPI index in that same isolated tool environment and ran the scan in their Terminal. The successful result is owner-supplied command-output evidence, not a successful agent-side network query. No application dependency, lockfile, deployed service or credential was changed.

## Completed audit evidence

The supplied output confirms pip-audit **2.10.1**, the repository's `backend/requirements.lock.txt` target and `--no-deps --disable-pip --strict`. The final result is **No known vulnerabilities found**. No failed or skipped package query is reported in that output.

The tool warned that fully hashing pinned dependencies is encouraged and suggested pip-compile. This is an open reproducibility improvement, not a vulnerability finding or a failed audit. No automatic fixes, application package upgrades or lockfile changes were made. Packages installed while setting up the auditor belong to its temporary environment; they are not changes to the application's virtual environment.

## Reproduce in an isolated tool environment

From the repository root:

```sh
audit_env=$(mktemp -d "${TMPDIR:-/tmp}/pdw-audit.XXXXXX")
python3 -m venv "$audit_env"
"$audit_env/bin/python" -m pip install --index-url https://pypi.org/simple pip-audit
"$audit_env/bin/python" -m pip_audit --no-deps --disable-pip --strict -r backend/requirements.lock.txt
```

Keep the tool environment separate from the application's `.venv`. The requirements file includes exact versions for the transitive packages, so `--no-deps --disable-pip` audits those pins without resolving/installing the app's dependencies. Do not add `--fix` or suppress findings before reviewing affected versions and upstream fixes. Record the tool version, date, summary, any package/advisory IDs and any failed/skipped package queries. A failed scan is not a pass.

The lockfile pins versions but does not include distribution hashes. Hash-based reproducibility and an advisory scan address different questions. A clean result concerns known advisories at the time queried; it is not a security certification or approval to expand staging access.

Reference: [pip-audit maintained package documentation](https://pypi.org/project/pip-audit/) for isolated installation, requirements-file auditing, strict mode and the no-resolution flags; checked November 23, 2026.

# Frontend dependency review — November 17, 2026

## Follow-up — November 23, 2026

The specific finding below is **closed by upstream advisory withdrawal**. GitHub's [reviewed advisory GHSA-fc5q-39xc-vjpf](https://github.com/advisories/GHSA-fc5q-39xc-vjpf) records withdrawal on November 18, with an update on November 19, stating that it is not a security issue. The project did not need a forced downgrade, dependency override or local vendor patch to address that withdrawn advisory. The original review remains below as dated evidence.

The owner ran a fresh `npm audit` from `frontend/` on November 23 and reported **zero vulnerabilities**. The agent's separate lockfile-only audit attempt could not reach `registry.npmjs.org` (`ENOTFOUND`), so that failed attempt is not counted as a clean result. The successful current audit is owner-reported evidence. Lockfile inventory still shows Vite 8.3.5, picomatch 4.0.7, tinyglobby 0.2.17 and fdir 6.5.0.

The agent also ran all **35 frontend tests successfully** and the TypeScript/Vite production build successfully on the current checkout. No dependency, lockfile, application source or hosted configuration was changed, and no new build was published. This closes the recorded frontend advisory/audit checkpoint as of this date; audits are time-specific and do not establish application security, a current backend audit or general production readiness.

Reproduction: `cd frontend && npm audit`, `npm test`, then `npm run build`. Keep audits read-only while assessing findings; review package updates separately rather than applying `npm audit fix --force` blindly.

## Original review — November 17, 2026

Installing `@auth0/auth0-react` 2.30.0 succeeded. The owner then supplied an npm audit report containing five high-severity findings. All five trace to one advisory: [GHSA-fc5q-39xc-vjpf](https://github.com/advisories/GHSA-fc5q-39xc-vjpf), a regular-expression denial of service in picomatch through 4.0.7. The advisory currently lists no patched version.

The installed affected chain is Vite 8.3.5 → tinyglobby 0.2.17 / fdir 6.5.0 → picomatch 4.0.7; Vite also depends directly on picomatch. The React Vite plugin inherits the finding through Vite. The supplied audit does not identify Auth0 as an affected package.

Do not apply npm's suggested forced downgrade to Vite 6.2.7 automatically. That would change the build-tool major version without establishing that the resulting dependency tree is secure and supported. No dependencies were downgraded or locally patched during this review, and the advisory remains unresolved.

The project binds its development server to loopback. Application source does not import picomatch, tinyglobby or fdir, or supply user-entered glob patterns to the build tooling. These observations limit the apparent exposure in this project; they do not constitute a proof that every transitive build-tool call is unreachable. Continue local development using trusted source/configuration and keep the Vite development server private. Hosted frontend delivery must use static build output, rather than exposing Vite's development server.

After the SDK installation, all 27 frontend tests and the production build passed. Passing tests do not resolve the security advisory. Recheck the advisory and audit the lockfile before the hosted release, assess any compatible upstream fix, and retain this finding in release review until resolved or explicitly assessed for the actual deployment. The restricted coding session cannot reach npm's advisory registry; the audit results above came from the owner's terminal.

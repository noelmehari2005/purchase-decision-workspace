# Account accessibility checkpoint

Started November 23, 2026. This extends the earlier main-workspace checks to account and recovery states. It is a guided developer review, not an independent usability study or WCAG conformance assessment. See [project checkpoints](project-checkpoints.md) for the current hosting scope and [earlier walkthrough](usability-walkthrough.md) for previously exercised decision screens.

## Scope and isolation

Use actual React account components with fictional responses in a temporary local preview. The preview intercepts every fetch and blocks unrecognized requests; it does not use Auth0, Render, Atlas or B2. Sign-in callbacks only display fictional feedback. Password-reset success is synthetic; restore returns a synthetic reauthentication error. Never use this fixture as evidence of real delivery, identity verification or account restoration.

The temporary files are under ignored `frontend/test-results/`, outside the production entry point. No identity bypass, fixture route or mock API is included in the deployed app. The preview uses a separate Vite config without an API proxy or repository environment-file loading.

## Source review completed

- Sign-in/create-account actions use native links or buttons, with unavailable actions disabled.
- Session checking and reset-result notices use `role="status"`; session errors use `role="alert"`.
- Password reset has an associated email label, native email validation and a required field.
- Email-verification refresh and sign-out actions have visible text labels.
- Pending deletion is a named Account recovery region with a heading, recovery deadline and explicit Restore account action.
- A closed recovery window has no Restore account action. Reauthentication errors expose a separate sign-in action.
- Account deletion is a native disclosure; its labeled confirmation field gates the action until the exact phrase is entered.
- Hosted connection/loading and error states expose status/alert markup. They currently lack their own main landmark and page heading; evaluate discoverability during the browser pass before closing this checkpoint.

These observations establish markup, not actual keyboard traversal, focus visibility or spoken output.

## Browser checklist

| Fictional state | Checks |
| --- | --- |
| Anonymous account | Reach Sign in/Create account with Tab; activate each without leaving the fixture. Expand Forgot your password? with the keyboard; verify label, required/email validation, busy state and neutral result. |
| Unverified account | Reach verification refresh and sign-out; inspect readable verification guidance. No private storage should appear. |
| Session-service error | Find the alert and retry action; verify keyboard activation and reachable focus after refresh. |
| Pending deletion | Navigate heading/deadline and Restore account; activate synthetic failure, then reach Sign in again to continue. No actual account request is made. |
| Closed recovery window | Confirm restoration is absent and the deadline/restriction remains understandable. |
| Active-account deletion | Expand disclosure and type the confirmation phrase to inspect enabled/disabled states; do not submit even in the fixture. |

For each state, record actual focus targets, visible outline, accessible name/role and viewport overflow. Check 320 CSS pixels separately from real 200% browser zoom. Native-control/forced-color behavior and actual VoiceOver announcements require their own observed results; do not infer them from source or DOM metadata.

## Verification and remaining work

November 23: all 35 existing frontend tests and the TypeScript/Vite production build passed after the focus correction below. These tests do not establish keyboard or screen-reader behavior. No dependency changed.

The coding environment could not listen on the preview port (`EPERM` on 127.0.0.1:5176). The owner started it successfully. Opening the server root loads the ordinary app, which needs a backend; this exercise instead uses `/test-results/account-accessibility.html?case=anonymous`. The correct fixture loaded with synthetic session/evaluation responses and no backend warning.

### Observed browser results

- Enter on Sign in produced only fictional feedback. Tab moved from Sign in to Create account and then to Forgot your password?; the focused button showed the authored 3px outline. Enter expanded the disclosure, and Tab reached the labeled email field.
- Submitting an invalid email kept focus on the field and exposed native `typeMismatch` validation. A valid fictional address returned the neutral synthetic reset-result status. This is not proof of sending an email or its spoken announcement.
- Enter on Restore account reproduced focus falling to the page body when the temporarily disabled button returned with a reauthentication error. Updated `AccountLifecycle.tsx` to focus its alert paragraph when a new error appears. On recheck, focus moved to the error with the visible 3px outline; Tab then reached Sign in again to continue, whose activation displayed only fictional feedback. The same error markup is shared with the deletion-request error branch, but that branch was not submitted in this pass.
- The closed-window fixture exposed the restriction and no restore button.
- The Delete account disclosure expanded by keyboard. The action became enabled for the exact confirmation phrase and disabled for a partial phrase. The deletion action was never submitted.
- The session-error fixture exposed its alert and retry action; Enter retried and retained the expected synthetic unavailable result.
- At 320 CSS pixels the recovery fixture's page width was also 320, with its restore control fitting inside the viewport. The temporary viewport override was reset afterward. This was not a 200% zoom test.

### Still pending

The unverified-account fixture immediately fell into the expired-session state, so verification-refresh/sign-out traversal is **not counted as passed**. Resolve the synthetic fixture timing/setup before drawing conclusions about the real app. Provider-hosted sign-in/reset screens, connection-screen landmark/discoverability improvements, actual VoiceOver output, 200% account-screen zoom and native/forced-color checks remain open. The account accessibility checkpoint is only partially complete.

The focus fix is local and not yet committed or published to GitHub Pages. No live account, email, deployment or database was changed during this browser pass.

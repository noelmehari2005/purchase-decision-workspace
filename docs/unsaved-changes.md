# Unsaved-change protection

Implemented locally November 23, 2026. Saving remains explicit. Reloading does not delete previously saved account records; it discards edits that have not been saved.

## Behavior

- Signed-in and signed-out workspaces request the browser's standard warning before reload, tab close or navigation away when actual workspace edits differ from the preserved state.
- The untouched fictional example does not trigger a warning. Switching decision steps or receiving calculation/session results does not count as an edit. Undoing edits to the preserved state clears the warning.
- A successful workspace save advances the preserved state to the server-acknowledged workspace. Save failures do not clear protection. Edits made while saving remain unsaved when they differ from the acknowledged state.
- Opening a saved workspace establishes a new preserved state. Discarding actual edits by opening another workspace requires confirmation before fetching it. Signing out likewise asks for confirmation before closing an edited workspace.
- A visible status explains unsaved edits. Signed-out users can cancel leaving to continue editing; the fictional demo has no account-save capability. Signing in is a navigation away, not an automatic transfer of the guest draft into the account.
- No automatic saves, local/session-storage draft persistence, background data uploads or new guest-account permissions were added. Security-driven session expiry or account revocation still closes private work immediately; it is not made optional by the warning. Existing explicit deletion confirmations retain their meaning.

## Browser boundary

The browser supplies the reload/close dialog and its button wording. It cannot offer an app-controlled Save action there: choose Cancel/Stay, save within the workspace if signed in, then retry leaving. Browsers require prior interaction and may omit the event, particularly for mobile app termination or crashes. This is a warning, not crash recovery or guaranteed durable storage. The listener exists only while edits differ and is removed on save/reversion/unmount.

Reference: [MDN beforeunload](https://developer.mozilla.org/en-US/docs/Web/API/Window/beforeunload_event).

## Verification

All 39 frontend tests and the TypeScript/Vite production build passed. Four new tests cover warning attachment/removal, repeated canceled attempts, independent listener cleanup, acknowledgement versus newer edits, undo, key-order-independent comparisons and significant draft/array changes.

An isolated browser fixture is prepared under ignored `frontend/test-results/unsaved-changes.html`. Every request is intercepted locally; no provider, email, database or real account is involved. The fixture supports a failed save and an explicitly held/released save to check edits during a request. Browser checks are pending the owner starting the preview server; the first connection was refused. No hosted deployment has been made for this change.

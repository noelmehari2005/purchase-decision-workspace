import {privateAccess} from './session'
import type {SessionStatus} from './session'

/** Display only the server-returned application identity, never a credential. */
export default function AccountIdentityDetails({status}:{status:SessionStatus|null}) {
  if(status?.mode!=='auth0'||!privateAccess(status))return null
  return <details aria-label="Signed-in account details">
    <summary>Account details</summary>
    <p>This identifier distinguishes your Purchie account from other accounts, even if their email addresses match. It does not grant review or publishing permissions.</p>
    <label className="field">Purchie account identifier
      <input readOnly value={status.user!.id} data-testid="verified-account-id" autoComplete="off" spellCheck={false}/>
    </label>
    <p className="hint">Use this identifier when confirming which account should receive access. Your password and sign-in credentials are not shown here.</p>
  </details>
}

import {useEffect,useRef,useState} from 'react'
import {sessionContextVersion,storageRequest,StorageRequestError} from './api'
import {setBearer} from './deployment'
import type {SessionStatus} from './session'

export function AccountLifecycle({status,onClosed,onReauthenticate,onRestored}:{status:SessionStatus;onClosed:(message:string)=>void;onReauthenticate?:()=>void;onRestored?:()=>void}) {
  const [confirmation,setConfirmation]=useState(''),[busy,setBusy]=useState(false),[error,setError]=useState(''),[reauth,setReauth]=useState(false)
  const errorRef=useRef<HTMLParagraphElement>(null)
  const alive=useRef(true),sessionVersion=useRef(sessionContextVersion())
  const active=()=>alive.current&&sessionVersion.current===sessionContextVersion()
  useEffect(()=>{alive.current=true;return()=>{alive.current=false}},[])
  useEffect(()=>{if(active()&&error)errorRef.current?.focus()},[error])
  const requestId=useRef(crypto.randomUUID())
  const pending=status.account_state==='pending_deletion'
  async function run(restore=false) {
    if(busy||!active())return
    setBusy(true);setError('');setReauth(false)
    try {
      if(restore) {
        const result=await storageRequest<{session_token?:string}>('/account/restore','POST',{})
        if(!active())return
        if(onRestored) {
          if(!result.session_token)throw new Error('Sign in again to reopen your restored account.')
          setBearer(result.session_token);onRestored()
        } else window.location.assign('/')
      } else {
        const result=await storageRequest<{delete_after:number;notification_status:string}>('/account/deletion-request','POST',
          {request_id:requestId.current,confirmation})
        if(!active())return
        onClosed(`Account deletion requested. To recover your data, sign in and choose Restore account before ${new Date(result.delete_after*1000).toLocaleString()}. Signing in alone does not cancel deletion. A notification email is queued; delivery has not been confirmed.`)
      }
    } catch(err) {if(active()){setError((err as Error).message);setReauth(err instanceof StorageRequestError&&err.code==='reauth_required')}}
    finally {if(active())setBusy(false)}
  }
  if(pending) return <section className="account-recovery" aria-label="Account recovery"><h2>Your account is pending deletion</h2>
    <p>Recovery deadline: <strong>{status.delete_after?new Date(status.delete_after*1000).toLocaleString():'Unavailable'}</strong>.</p>
    <p>Your saved workspaces are closed. Signing in does not cancel deletion.</p>
    {status.can_restore?<button type="button" className="primary" disabled={busy} onClick={()=>void run(true)}>{busy?'Restoring…':'Restore account'}</button>:
      <p>The recovery window has ended. Your account cannot be restored.</p>}
    <p className="hint">Notification status: {status.notification_status==='sent'?'Sent':status.notification_status==='sending'?'Sending':'Queued; delivery not confirmed'}.</p>
    {error&&<p className="error" role="alert" tabIndex={-1} ref={errorRef}>{error}</p>}{reauth&&<>{onReauthenticate?<button onClick={()=>{if(active())onReauthenticate()}}>Sign in again to continue</button>:<a href="/api/v1/auth/login" onClick={event=>{if(!active())event.preventDefault()}}>Sign in again to continue</a>}</>}
  </section>
  return <details className="account-deletion"><summary>Delete account</summary>
    <p>Start a 30-day recovery window for this account and all its saved workspaces and reviews. You will be signed out. Your data stays unavailable unless you sign in and explicitly restore the account before the deadline.</p>
    <p>After the recovery window, deletion is permanent. You can download your saved data before continuing.</p>
    {!status.notification_delivery_configured&&<p className="notice">Email delivery is not configured in this local build. A deletion notice will be queued, but will not be sent until delivery is configured and the maintenance job runs.</p>}
    <label className="field"><span>Type DELETE MY ACCOUNT to continue</span><input value={confirmation} maxLength={40} autoComplete="off" onChange={e=>setConfirmation(e.target.value)}/></label>
    <button className="danger" type="button" disabled={busy||confirmation!=='DELETE MY ACCOUNT'} onClick={()=>void run()}>{busy?'Requesting deletion…':'Start account deletion'}</button>
    {error&&<p className="error" role="alert" tabIndex={-1} ref={errorRef}>{error}</p>}{reauth&&<>{onReauthenticate?<button onClick={()=>{if(active())onReauthenticate()}}>Sign in again to continue</button>:<a href="/api/v1/auth/login" onClick={event=>{if(!active())event.preventDefault()}}>Sign in again to continue</a>}</>}
  </details>
}

export interface SessionStatus {
  account_state?:'active'|'pending_deletion'; delete_after?:number|null; can_restore?:boolean; notification_status?:string|null; notification_delivery_configured?:boolean;
  mode:'local'|'auth0'; configured:boolean; authenticated:boolean; verified?:boolean;
  user?:{id:string;email:string}; csrf?:string; idle_until?:number; absolute_until?:number;
}
export function privateAccess(status:SessionStatus|null):boolean {
  return (!status?.account_state||status.account_state==='active') && status?.authenticated===true && status.verified===true && !!status.user?.id && !!status.csrf
}
export function sessionDeadline(status:SessionStatus):number {
  const values=[status.idle_until,status.absolute_until]
  if (values.some(value=>typeof value!=='number' || !Number.isFinite(value))) return 0
  return Math.min(status.idle_until!,status.absolute_until!)*1000
}
export function workspaceIdentity(status:SessionStatus):string {
  if (status.mode==='local') return 'local'
  return privateAccess(status) ? `${status.user!.id}:${status.csrf}` : 'demo'
}

export function requiresSignIn(code:string):boolean {
  return ['session_required','session_expired','session_revoked','fresh_auth_required'].includes(code)
}

/** Scope every authenticated account operation, including recovery-only sessions. */
export function accountSessionIdentity(status:SessionStatus|null):string {
  if(!status||status.mode!=='auth0'||!status.authenticated)return status?.mode==='local'?'local':'demo'
  return JSON.stringify([status.user?.id||null,status.csrf||null,status.verified===true,status.account_state||'active'])
}

/** Independent current-epoch registry. Metadata only; disabled until configured. */
const SOURCE='atlas:6afd0fee51f5c66b18160bf4:pdw_staging'
const DOMAIN='PDW-CONTROL-REGISTRY-1'
const MAX_BODY=4096
const encoder=new TextEncoder()
const hex=(value,n)=>typeof value==='string'&&new RegExp(`^[0-9a-f]{${n}}$`).test(value)
const exact=(value,keys)=>value!==null&&typeof value==='object'&&!Array.isArray(value)&&
  Object.keys(value).sort().join(',')===[...keys].sort().join(',')
export const canonical=value=>JSON.stringify(value,(_key,item)=>
  item&&typeof item==='object'&&!Array.isArray(item)?Object.fromEntries(Object.keys(item).sort().map(k=>[k,item[k]])):item)
const toHex=bytes=>Array.from(new Uint8Array(bytes),b=>b.toString(16).padStart(2,'0')).join('')
const fromHex=value=>Uint8Array.from(value.match(/../g),pair=>parseInt(pair,16))
export const digest=async value=>toHex(await crypto.subtle.digest('SHA-256',encoder.encode(value)))
const keyFor=secret=>crypto.subtle.importKey('raw',fromHex(secret),{name:'HMAC',hash:'SHA-256'},false,['sign','verify'])
export const sign=async(secret,message)=>toHex(await crypto.subtle.sign('HMAC',await keyFor(secret),encoder.encode(message)))

export function validatePointer(p) {
  if(!exact(p,['version','source_id','genesis_epoch','genesis_root_sha256','generation','epoch','root_sha256','previous_etag','sealed_previous'])||
      p.version!==1||p.source_id!==SOURCE||!hex(p.genesis_epoch,32)||!hex(p.genesis_root_sha256,64)||
      !Number.isSafeInteger(p.generation)||p.generation<0||p.generation>1_000_000||!hex(p.epoch,32)||!hex(p.root_sha256,64))throw new Error('Invalid pointer')
  if(p.generation===0) {
    if(p.epoch!==p.genesis_epoch||p.root_sha256!==p.genesis_root_sha256||p.previous_etag!==null||p.sealed_previous!==null)throw new Error('Invalid genesis')
  } else {
    const s=p.sealed_previous
    if(!hex(p.previous_etag,64)||!exact(s,['epoch','root_sha256','head_sha256','next_sequence'])||
        !hex(s.epoch,32)||!hex(s.root_sha256,64)||!hex(s.head_sha256,64)||
        !Number.isSafeInteger(s.next_sequence)||s.next_sequence<1||s.next_sequence>1000||s.epoch===p.epoch)throw new Error('Invalid predecessor')
  }
  return p
}

function transition(current,pointer,etag) {
  validatePointer(pointer)
  if(current===undefined||current===null) {
    if(pointer.generation!==0)return null
    return {pointer,etag}
  }
  validatePointer(current.pointer)
  if(!hex(current.etag,64))throw new Error('Invalid stored pointer')
  if(current.etag===etag&&canonical(current.pointer)===canonical(pointer))return current
  const old=current.pointer,s=pointer.sealed_previous
  if(pointer.genesis_epoch!==old.genesis_epoch||pointer.genesis_root_sha256!==old.genesis_root_sha256||
      pointer.generation!==old.generation+1||pointer.previous_etag!==current.etag||
      !s||s.epoch!==old.epoch||s.root_sha256!==old.root_sha256)return null
  return {pointer,etag}
}

const json=(body,status=200)=>new Response(canonical(body),{status,headers:{
  'Content-Type':'application/json','Cache-Control':'no-store','X-Content-Type-Options':'nosniff'}})
async function boundedText(request) {
  const reader=request.body?.getReader();if(!reader)return ''
  let size=0;const chunks=[]
  try {
    while(true) {
      const {done,value}=await reader.read();if(done)break
      size+=value.length
      if(size>MAX_BODY){await reader.cancel();throw new Error('Body bound')}
      chunks.push(value)
    }
  } finally {reader.releaseLock()}
  const bytes=new Uint8Array(size);let offset=0
  for(const part of chunks){bytes.set(part,offset);offset+=part.length}
  return new TextDecoder('utf-8',{fatal:true}).decode(bytes)
}

/** SQLite-backed namespace: one singleton row, atomic forward-only publication. */
export class ControlRegistry {
  constructor(ctx,_env){this.ctx=ctx}
  async fetch(request) {
    try {
      const path=new URL(request.url).pathname,body=JSON.parse(await boundedText(request))
      if(request.method!=='POST')return json({status:'not_found'},404)
      if(path==='/v1/read') {
        if(!exact(body,['genesis_epoch','genesis_root_sha256'])||!hex(body.genesis_epoch,32)||!hex(body.genesis_root_sha256,64))return json({status:'invalid'},400)
        const current=await this.ctx.storage.get('current')
        if(!current)return json({pointer:null,etag:null})
        validatePointer(current.pointer)
        if(current.pointer.genesis_epoch!==body.genesis_epoch||current.pointer.genesis_root_sha256!==body.genesis_root_sha256)return json({status:'conflict'},409)
        return json(current)
      }
      if(path!=='/v1/publish')return json({status:'not_found'},404)
      const pointer=validatePointer(body),etag=await digest(canonical(pointer))
      const result=await this.ctx.storage.transaction(async txn=>{
        const current=await txn.get('current'),next=transition(current,pointer,etag)
        if(next===null)return null
        if(!current||next.etag!==current.etag)await txn.put('current',next)
        return next
      })
      return result===null?json({status:'conflict'},409):json(result)
    } catch {return json({status:'unavailable'},503)}
  }
}

export async function handleRegistry(request,env,{clock=()=>Date.now()}={}) {
  const secret=env.PDW_CONTROL_REGISTRY_SECRET
  if(env.PDW_CONTROL_REGISTRY_ENABLED!=='1'||!hex(secret,64))return json({status:'not_found'},404)
  let stamp,nonce,path,text
  try {
    const url=new URL(request.url);path=url.pathname
    const fixture=path.startsWith('/v1/fixture/')
    if(request.method!=='POST'||url.search||!['/v1/read','/v1/publish','/v1/fixture/read','/v1/fixture/publish'].includes(path)||
        (!fixture&&env.PDW_CONTROL_REGISTRY_LIVE_ENABLED!=='1'))return json({status:'not_found'},404)
    stamp=request.headers.get('X-PDW-Timestamp');nonce=request.headers.get('X-PDW-Nonce')
    const signature=request.headers.get('X-PDW-Signature')
    if(!/^\d{10,12}$/.test(stamp||'')||Math.abs(Math.floor(clock()/1000)-Number(stamp))>120||!hex(nonce,32)||!hex(signature,64))throw new Error()
    text=await boundedText(request)
    const message=`${DOMAIN}\nPOST\n${path}\n${stamp}\n${nonce}\n${await digest(text)}`
    if(!await crypto.subtle.verify('HMAC',await keyFor(secret),fromHex(signature),encoder.encode(message)))throw new Error()
  } catch {return json({status:'unauthorized'},401)}
  try {
    const fixture=path.startsWith('/v1/fixture/'),requestPayload=JSON.parse(text)
    let name='pdw-staging-controls-v1',internalPath=path
    if(fixture) {
      if(!hex(requestPayload.genesis_epoch,32))throw new Error()
      name='pdw-staging-controls-fixture-'+requestPayload.genesis_epoch
      internalPath=path.replace('/v1/fixture/','/v1/')
    }
    const id=env.CONTROL_REGISTRY.idFromName(name)
    const response=await env.CONTROL_REGISTRY.get(id).fetch(new Request('https://registry.invalid'+internalPath,{method:'POST',body:text}))
    const body=await response.text()
    if(encoder.encode(body).length>MAX_BODY)throw new Error()
    const signature=await sign(secret,`${DOMAIN}-RESPONSE\n${nonce}\n${response.status}\n${await digest(body)}`)
    return new Response(body,{status:response.status,headers:{'Content-Type':'application/json','Cache-Control':'no-store',
      'X-Content-Type-Options':'nosniff','X-PDW-Response-Signature':signature}})
  } catch {return json({status:'unavailable'},503)}
}

export default {fetch:handleRegistry}

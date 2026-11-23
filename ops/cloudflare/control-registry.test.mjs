import test from 'node:test'
import assert from 'node:assert/strict'
import {ControlRegistry,handleRegistry,canonical,digest,sign,validatePointer} from './control-registry.mjs'

const secret='ab'.repeat(32),stamp=1795000000,nonce='c'.repeat(32)
const genesis={version:1,source_id:'atlas:6afd0fee51f5c66b18160bf4:pdw_staging',
  genesis_epoch:'a'.repeat(32),genesis_root_sha256:'b'.repeat(64),generation:0,
  epoch:'a'.repeat(32),root_sha256:'b'.repeat(64),previous_etag:null,sealed_previous:null}
class Storage {
  values=new Map();queue=Promise.resolve()
  async get(key){return structuredClone(this.values.get(key))}
  async put(key,value){this.values.set(key,structuredClone(value))}
  async transaction(action){
    const execute=async()=>{
      const before=structuredClone(this.values)
      try{return await action(this)}catch(error){this.values=before;throw error}
    }
    const pending=this.queue.then(execute);this.queue=pending.catch(()=>{});return pending
  }
}
function fixture(){
  const storage=new Storage(),object=new ControlRegistry({storage},{})
  return {storage,object,env:{PDW_CONTROL_REGISTRY_ENABLED:'1',PDW_CONTROL_REGISTRY_LIVE_ENABLED:'1',PDW_CONTROL_REGISTRY_SECRET:secret,
    CONTROL_REGISTRY:{idFromName:name=>name,get:()=>object}}}
}
async function request(path,body,{time=stamp,signatureBody=body,key=secret}={}) {
  const raw=canonical(body)
  const signature=await sign(key,`PDW-CONTROL-REGISTRY-1\nPOST\n${path}\n${time}\n${nonce}\n${await digest(canonical(signatureBody))}`)
  return new Request('https://registry.example'+path,{method:'POST',body:raw,headers:{
    'X-PDW-Timestamp':String(time),'X-PDW-Nonce':nonce,'X-PDW-Signature':signature}})
}
const call=async(env,path,body,options)=>handleRegistry(await request(path,body,options),env,{clock:()=>stamp*1000})
async function successor(old,letter='d') {
  return {...old,generation:old.generation+1,epoch:letter.repeat(32),root_sha256:letter.repeat(64),
    previous_etag:await digest(canonical(old)),sealed_previous:{epoch:old.epoch,root_sha256:old.root_sha256,
      head_sha256:'e'.repeat(64),next_sequence:3}}
}

test('disabled or unsigned requests never access storage',async()=>{
  const {env,storage}=fixture()
  assert.equal((await call({...env,PDW_CONTROL_REGISTRY_ENABLED:'0'},'/v1/publish',genesis)).status,404)
  assert.equal((await handleRegistry(new Request('https://registry.example/v1/read',{method:'POST'}),env)).status,401)
  assert.equal(storage.values.size,0)
})
test('fresh authentication binds path, body, secret and timestamp',async()=>{
  for(const options of [{time:stamp-121},{key:'ff'.repeat(32)},{signatureBody:{wrong:true}}]) {
    const {env,storage}=fixture()
    assert.equal((await call(env,'/v1/publish',genesis,options)).status,401)
    assert.equal(storage.values.size,0)
  }
})
test('initialization, signed read and idempotent publication survive new object instance',async()=>{
  const {env,storage}=fixture()
  const response=await call(env,'/v1/publish',genesis),raw=await response.text()
  assert.equal(response.status,200)
  assert.equal(response.headers.get('X-PDW-Response-Signature'),
    await sign(secret,`PDW-CONTROL-REGISTRY-1-RESPONSE\n${nonce}\n200\n${await digest(raw)}`))
  const restarted=new ControlRegistry({storage},{})
  env.CONTROL_REGISTRY.get=()=>restarted
  const context={genesis_epoch:genesis.genesis_epoch,genesis_root_sha256:genesis.genesis_root_sha256}
  assert.deepEqual((await (await call(env,'/v1/read',context)).json()).pointer,genesis)
  assert.equal((await call(env,'/v1/publish',genesis)).status,200)
  assert.equal(storage.values.size,1)
})
test('concurrent successors have one winner, old publication cannot roll it back',async()=>{
  const {env}=fixture();await call(env,'/v1/publish',genesis)
  const candidates=await Promise.all([successor(genesis,'d'),successor(genesis,'f')])
  const results=await Promise.all(candidates.map(p=>call(env,'/v1/publish',p)))
  assert.deepEqual(results.map(r=>r.status).sort(),[200,409])
  assert.equal((await call(env,'/v1/publish',genesis)).status,409)
})
test('wrong deployment, missing predecessor and invalid fields cannot change current pointer',async()=>{
  const {env,storage}=fixture();await call(env,'/v1/publish',genesis)
  const next=await successor(genesis)
  for(const p of [{...next,generation:2},{...next,previous_etag:'0'.repeat(64)},
    {...next,genesis_epoch:'0'.repeat(32)},{...next,unapproved:'field'}]) {
    const response=await call(env,'/v1/publish',p)
    assert.ok(response.status>=400)
    assert.deepEqual((await storage.get('current')).pointer,genesis)
  }
  assert.throws(()=>validatePointer({...genesis,generation:true}))
})
test('body size and unsupported methods are bounded without metadata access',async()=>{
  const {env,storage}=fixture()
  assert.equal((await handleRegistry(new Request('https://registry.example/v1/read'),env)).status,404)
  const large={text:'x'.repeat(5000)}
  assert.equal((await call(env,'/v1/publish',large)).status,401)
  assert.equal(storage.values.size,0)
})
test('fixture requests use a separate named object and cannot enable the live route',async()=>{
  const {env}=fixture(),names=[];const objects=new Map()
  env.PDW_CONTROL_REGISTRY_LIVE_ENABLED='0'
  env.CONTROL_REGISTRY.get=name=>{
    names.push(name)
    if(!objects.has(name))objects.set(name,new ControlRegistry({storage:new Storage()},{}))
    return objects.get(name)
  }
  assert.equal((await call(env,'/v1/publish',genesis)).status,404)
  assert.equal((await call(env,'/v1/fixture/publish',genesis)).status,200)
  assert.deepEqual(names,['pdw-staging-controls-fixture-'+genesis.genesis_epoch])
  assert.equal(objects.has('pdw-staging-controls-v1'),false)
})

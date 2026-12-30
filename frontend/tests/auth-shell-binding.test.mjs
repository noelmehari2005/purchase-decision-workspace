import test,{afterEach} from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync,mkdirSync,writeFileSync,unlinkSync} from 'node:fs'
import {randomUUID} from 'node:crypto'
import ts from 'typescript'
import './react-loader.mjs'
import {setSessionContext} from '../src/api.ts'
import {setBearer,transport} from '../src/deployment.ts'

// Run the actual AuthShell handlers with delayed fictional transport. These
// checks do not exercise a browser, a provider callback or a real account.
let host
const hooksKey='pdw-auth-shell-test-'+randomUUID()
globalThis[hooksKey]={
  useState:initial=>host.state(initial),useRef:initial=>host.ref(initial),
  useEffect:(effect,deps)=>host.effect(effect,deps),
  useCallback:(callback,deps)=>host.callback(callback,deps),
}
const hooksUrl='data:text/javascript,'+encodeURIComponent(`
  const hooks=globalThis[${JSON.stringify(hooksKey)}];
  export const useState=hooks.useState,useRef=hooks.useRef,useEffect=hooks.useEffect,useCallback=hooks.useCallback;
`)
const folder=new URL('../test-results/',import.meta.url)
mkdirSync(folder,{recursive:true})
const output=new URL(`auth-shell-${randomUUID()}.mjs`,folder)
const compiled=ts.transpileModule(readFileSync(new URL('../src/AuthShell.tsx',import.meta.url),'utf8'),
  {compilerOptions:{module:ts.ModuleKind.ESNext,jsx:ts.JsxEmit.ReactJSX,target:ts.ScriptTarget.ES2022}}).outputText
writeFileSync(output,compiled.replace(/from ['"]\.\//g,"from '../src/").replace("from 'react'",`from '${hooksUrl}'`))
let AuthShell
try {({default:AuthShell}=await import(output.href))} finally {unlinkSync(output);delete globalThis[hooksKey]}

const originals={fetch:globalThis.fetch,window:globalThis.window,document:globalThis.document}
const mounted=[]
const turn=()=>new Promise(resolve=>setImmediate(resolve))
afterEach(()=>{
  for(const instance of mounted.splice(0))instance.unmount()
  globalThis.fetch=originals.fetch;globalThis.window=originals.window;globalThis.document=originals.document
  setSessionContext(null);setBearer(null)
})
const changed=(before,after)=>!before||!after||before.length!==after.length||after.some((value,index)=>!Object.is(value,before[index]))
function renderer(props) {
  const slots=[],pending=[]
  let cursor=0
  const instance={
    state(initial) {
      const slot=slots[cursor++]??={value:typeof initial==='function'?initial():initial}
      return [slot.value,value=>{slot.value=typeof value==='function'?value(slot.value):value}]
    },
    ref(initial) {return slots[cursor++]??={current:initial}},
    callback(callback,deps) {
      const slot=slots[cursor++]??={}
      if(changed(slot.deps,deps)){slot.value=callback;slot.deps=deps}
      return slot.value
    },
    effect(effect,deps) {
      const slot=slots[cursor++]??={}
      if(changed(slot.deps,deps)){
        pending.push(()=>{slot.cleanup?.();slot.cleanup=effect()});slot.deps=deps
      }
    },
    render() {
      host=instance;cursor=0
      const tree=AuthShell(props)
      for(const effect of pending.splice(0))effect()
      return tree
    },
    unmount() {for(const slot of slots){slot.cleanup?.();slot.cleanup=undefined}},
  }
  mounted.push(instance)
  return instance
}
function nodes(tree) {
  if(Array.isArray(tree))return tree.flatMap(nodes)
  if(!tree||typeof tree!=='object')return []
  return [tree,...nodes(tree.props?.children)]
}
function control(tree,type,label) {
  const node=nodes(tree).find(item=>item.type===type&&(!label||item.props.children===label))
  assert.ok(node,`Missing ${label||type}`)
  return node.props
}
function lifecycle(tree) {
  const node=nodes(tree).find(item=>typeof item.type==='function'&&item.type.name==='AccountLifecycle')
  assert.ok(node,'Missing current account lifecycle')
  return node.props
}
function text(tree) {
  if(Array.isArray(tree))return tree.map(text).join(' ')
  if(tree&&typeof tree==='object')return text(tree.props?.children)
  return tree==null?'':String(tree)
}
function deferred() {
  let resolve
  const promise=new Promise(yes=>{resolve=yes})
  return {promise,resolve}
}
function session(owner='a',csrf='csrf-'+owner,pending=false) {
  return {mode:'auth0',configured:true,authenticated:true,verified:true,
    user:{id:'owner-'+owner,email:'same@example.invalid'},csrf,account_state:pending?'pending_deletion':'active',
    can_restore:true,idle_until:Date.now()/1000+3600,absolute_until:Date.now()/1000+86400}
}
function environment() {
  const listeners=new Map(),logout=[]
  const location={href:'https://fixture.invalid/workspace/',search:''}
  globalThis.window={location,
    history:{replaceState(_state,_title,url){location.href=String(url);location.search=new URL(url).search}},
    addEventListener(name,callback){if(!listeners.has(name))listeners.set(name,new Set());listeners.get(name).add(callback)},
    removeEventListener(name,callback){listeners.get(name)?.delete(callback)},
    dispatchEvent(event){for(const callback of [...listeners.get(event.type)||[]])callback(event)},
    confirm:()=>true,
  }
  globalThis.document={visibilityState:'visible'}
  const component=renderer({hosted:{login:()=>{},logout:()=>logout.push(true)}})
  return {component,logout,refresh:()=>window.dispatchEvent(new Event('pdw-auth-required'))}
}

test('current restoration starts a fresh session check and ignores an older pending rejection',async()=>{
  setSessionContext('csrf-a');setBearer('old-app-token')
  const oldPoll=deferred(),calls=[]
  let current=session('a','csrf-a',true)
  globalThis.fetch=async(path,options)=>{
    assert.equal(path,'/api/v1/auth/session');calls.push(options.headers.Authorization)
    if(calls.length===2)return oldPoll.promise
    return Response.json(current)
  }
  const f=environment()
  f.component.render();await turn()
  let tree=f.component.render()
  f.refresh();assert.equal(calls.length,2)
  current=session('a','restored-csrf-a')
  setBearer('restored-app-token')
  lifecycle(tree).onRestored()
  await turn();tree=f.component.render()
  assert.equal(calls.length,3,'Restoration must not wait behind the obsolete session check')
  assert.equal(lifecycle(tree).status.csrf,'restored-csrf-a')
  oldPoll.resolve(Response.json({code:'session_revoked',message:'Earlier session rejected.'},{status:401}))
  await turn();tree=f.component.render()
  assert.equal(lifecycle(tree).status.csrf,'restored-csrf-a')
  assert.deepEqual(transport().headers,{Authorization:'Bearer restored-app-token'})
  assert.ok(!text(tree).includes('Your private workspace was closed'))
})

test('a late logout cannot close the replacement account or call provider logout',async()=>{
  setSessionContext('csrf-a');setBearer('account-a-app-token')
  const logoutReply=deferred()
  let current=session('a')
  globalThis.fetch=async(path)=>{
    if(path==='/api/v1/auth/session')return Response.json(current)
    assert.equal(path,'/api/v1/auth/logout')
    return logoutReply.promise
  }
  const f=environment()
  f.component.render();await turn()
  control(f.component.render(),'button','Sign out').onClick()
  current=session('b');setBearer('account-b-app-token');f.refresh()
  await turn()
  let tree=f.component.render()
  assert.equal(lifecycle(tree).status.user.id,'owner-b')
  logoutReply.resolve(Response.json({signed_out:true}))
  await turn();tree=f.component.render()
  assert.equal(lifecycle(tree).status.user.id,'owner-b')
  assert.equal(control(tree,'button','Sign out').disabled,false)
  assert.deepEqual(f.logout,[])
  assert.deepEqual(transport().headers,{Authorization:'Bearer account-b-app-token'})
  assert.ok(!text(tree).includes('Signed out. Saved workspaces remain'))
})

test('a password reset crossing sign-in cannot leave busy controls or an earlier notice',async()=>{
  setSessionContext(null);setBearer(null)
  const resetReply=deferred()
  let current={mode:'auth0',configured:true,authenticated:false}
  globalThis.fetch=async(path)=>{
    if(path==='/api/v1/auth/session')return Response.json(current)
    assert.equal(path,'/api/v1/auth/password-reset')
    return resetReply.promise
  }
  const f=environment()
  f.component.render();await turn()
  control(f.component.render(),'input').onChange({target:{value:'fictional@example.invalid'}})
  control(f.component.render(),'form').onSubmit({preventDefault(){}})
  assert.equal(control(f.component.render(),'button','Request password reset').disabled,true)
  current=session('b');setBearer('account-b-app-token');f.refresh()
  await turn()
  let tree=f.component.render()
  assert.equal(lifecycle(tree).status.user.id,'owner-b')
  assert.equal(control(tree,'button','Sign out').disabled,false)
  resetReply.resolve(Response.json({message:'Earlier reset notice must be ignored.'}))
  await turn();tree=f.component.render()
  assert.equal(control(tree,'button','Sign out').disabled,false)
  assert.equal(lifecycle(tree).status.user.id,'owner-b')
  assert.ok(!text(tree).includes('Earlier reset notice must be ignored.'))
})

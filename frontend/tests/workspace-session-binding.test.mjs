import test,{afterEach} from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync,mkdirSync,writeFileSync,unlinkSync} from 'node:fs'
import {randomUUID} from 'node:crypto'
import ts from 'typescript'
import './react-loader.mjs'
import {invalidateSessionContext,setSessionContext,StorageRequestError} from '../src/api.ts'
import {setBearer,transport} from '../src/deployment.ts'

// Execute the actual component's handlers/effect cleanup with controlled hooks
// and delayed transport. This is not a browser or live-provider acceptance test.
let host
const hooksKey='pdw-workspace-session-test-'+randomUUID()
globalThis[hooksKey]={
  useState:initial=>host.state(initial),
  useRef:initial=>host.ref(initial),
  useEffect:(effect,deps)=>host.effect(effect,deps),
}
const hooksUrl='data:text/javascript,'+encodeURIComponent(`
  const hooks=globalThis[${JSON.stringify(hooksKey)}];
  export const useState=hooks.useState,useRef=hooks.useRef,useEffect=hooks.useEffect;
`)
const folder=new URL('../test-results/',import.meta.url)
mkdirSync(folder,{recursive:true})
async function loadComponent(name) {
  const output=new URL(`session-binding-${randomUUID()}.mjs`,folder)
  const compiled=ts.transpileModule(readFileSync(new URL(`../src/${name}.tsx`,import.meta.url),'utf8'),
    {compilerOptions:{module:ts.ModuleKind.ESNext,jsx:ts.JsxEmit.ReactJSX,target:ts.ScriptTarget.ES2022}}).outputText
  writeFileSync(output,compiled.replace(/from ['"]\.\//g,"from '../src/").replace("from 'react'",`from '${hooksUrl}'`))
  try {return (await import(output.href))[name]} finally {unlinkSync(output)}
}
const WorkspaceStorage=await loadComponent('WorkspaceStorage')
const AccountLifecycle=await loadComponent('AccountLifecycle')
const DeleteWorkspace=await loadComponent('DeleteWorkspace')
delete globalThis[hooksKey]

const originals={fetch:globalThis.fetch,window:globalThis.window}
const turn=()=>new Promise(resolve=>setImmediate(resolve))
afterEach(()=>{globalThis.fetch=originals.fetch;globalThis.window=originals.window;setSessionContext(null);setBearer(null)})

function renderer(props,Component=WorkspaceStorage) {
  const slots=[],pending=[]
  let cursor=0
  const instance={
    state(initial) {
      const slot=slots[cursor++]??={value:typeof initial==='function'?initial():initial}
      return [slot.value,value=>{slot.value=typeof value==='function'?value(slot.value):value}]
    },
    ref(initial) {return slots[cursor++]??={current:initial}},
    effect(effect,deps) {
      const slot=slots[cursor++]??={}
      if(!slot.deps||deps.some((value,index)=>!Object.is(value,slot.deps[index]))) {
        pending.push(()=>{slot.cleanup?.();slot.cleanup=effect()});slot.deps=deps
      }
    },
    render() {
      host=instance;cursor=0
      const tree=Component(props)
      for(const effect of pending.splice(0))effect()
      return tree
    },
    unmount() {for(const slot of slots)slot.cleanup?.()},
  }
  return instance
}
function nodes(tree) {
  if(Array.isArray(tree))return tree.flatMap(nodes)
  if(!tree||typeof tree!=='object')return []
  return [tree,...nodes(tree.props?.children)]
}
function control(tree,type,label) {
  const element=nodes(tree).find(node=>node.type===type&&(!label||node.props.children===label))
  assert.ok(element,`Missing ${label||type}`)
  return element.props
}
function deferred() {
  let resolve,reject
  const promise=new Promise((yes,no)=>{resolve=yes;reject=no})
  return {promise,resolve,reject}
}
async function fixture(operation,{delayList=false}={}) {
  setSessionContext('account-one')
  const changes=[],loads=[],saves=[],calls=[],pending=deferred(),list=deferred()
  const state={schemaVersion:1,title:'Fictional current workspace',timezone:'UTC',tasks:[],customNeeds:'',
    requirements:{ram:'',storage:'',ceiling:'',noLimit:false,compatibility:false},preferences:{},records:[],
    plan:{savings:'0',contribution:'0',firstDate:'2026-01-01',targetDate:'',essential:false,useBudget:false,
      income:'',housing:'',food:'',transportation:'',other:'',goals:'',buffer:'',useScenario:false,
      category:'transportation',reduction:'',allocation:''},outcome:'Investigate',reason:''}
  const record={id:'owned-record',revision:2,created_at:'2026-01-01T00:00:00Z',updated_at:'2026-01-02T00:00:00Z',
    state:{...state,title:'Fictional saved workspace'}}
  const location={href:'https://fixture.invalid/workspace/',search:''}
  globalThis.window={location,confirm:()=>true,history:{replaceState(_state,_title,url){
    location.href=String(url);location.search=new URL(url).search;changes.push(location.href)
  }}}
  globalThis.fetch=async(path,options)=>{
    calls.push([path,options.method])
    if(path==='/api/v1/decisions') {
      if(options.method==='GET')return Response.json({items:[{id:record.id,title:record.state.title,revision:2,updated_at:record.updated_at}]})
      return Response.json(await pending.promise)
    }
    if(path===`/api/v1/decisions/${record.id}`)return Response.json(await pending.promise)
    if(path==='/api/v1/decisions?offset=0&limit=10')return Response.json(delayList?await list.promise:{items:[]})
    if(path.includes('/snapshots?'))return Response.json({items:[]})
    throw new Error('Unexpected request: '+path)
  }
  const component=renderer({state,accountMode:'auth0',hasUnsavedChanges:false,
    onLoad:value=>loads.push(value),onSaved:value=>saves.push(value),onReady:()=>{},onTitle:()=>{},onTimezone:()=>{}})
  component.render();await turn()
  let tree=component.render()
  if(operation==='open') {
    control(tree,'select').onChange({target:{value:record.id}})
    tree=component.render()
  }
  const label=operation==='save'?'Save workspace':'Open selected and discard unsaved edits'
  control(tree,'button',label).onClick()
  assert.equal(calls.length,2)
  return {component,record,pending,list,changes,loads,saves,calls}
}

for(const operation of ['save','open']) {
  for(const close of ['unmount','account change','sign out']) {
    test(`late ${operation} completion cannot update callbacks or URL after ${close}`,async()=>{
      const f=await fixture(operation)
      if(close==='unmount')f.component.unmount()
      else setSessionContext(close==='account change'?'account-two':null)
      f.pending.resolve(f.record);await turn()
      assert.deepEqual(f.changes,[])
      assert.deepEqual(f.loads,[]);assert.deepEqual(f.saves,[])
      assert.equal(f.calls.length,2,'A closed account must not start a follow-up read')
      f.component.unmount()
    })
  }
  test(`current-account ${operation} still applies its record and URL`,async()=>{
    const f=await fixture(operation)
    f.pending.resolve(f.record);await turn()
    assert.deepEqual(operation==='save'?f.saves:f.loads,[f.record.state])
    assert.deepEqual(f.changes,['https://fixture.invalid/workspace/?decision=owned-record'])
    f.component.unmount()
  })
}

test('a delayed post-save list cannot populate a replacement account',async()=>{
  const f=await fixture('save',{delayList:true})
  f.pending.resolve(f.record);await turn()
  assert.equal(f.calls.length,3)
  setSessionContext('account-two')
  f.list.resolve({items:[{id:'earlier-account',title:'Must be ignored',revision:1}]});await turn()
  const tree=f.component.render()
  assert.equal(nodes(tree).some(node=>node.type==='option'&&node.props.value==='earlier-account'),false)
  f.component.unmount()
})

test('explicit invalidation blocks a late save even when the CSRF stays the same',async()=>{
  const f=await fixture('save')
  invalidateSessionContext()
  setSessionContext('account-one')
  f.pending.resolve(f.record);await turn()
  assert.deepEqual(f.changes,[]);assert.deepEqual(f.saves,[])
  assert.equal(f.calls.length,2)
  f.component.unmount()
})

test('late failures after account change do not show an earlier account error',async()=>{
  const f=await fixture('open')
  setSessionContext('account-two')
  f.pending.reject(new Error('Earlier account failure'));await turn()
  assert.equal(nodes(f.component.render()).some(node=>node.props?.role==='alert'),false)
  f.component.unmount()
})

function lifecycleFixture(restore,{local=false,providerReauthentication=true}={}) {
  setSessionContext('account-one');setBearer('account-one-app-token')
  const pending=deferred(),restored=[],closed=[],redirects=[],reauthenticated=[]
  globalThis.window={location:{assign:url=>redirects.push(url)},dispatchEvent:()=>{}}
  globalThis.fetch=async(path,options)=>{
    assert.equal(path,restore?'/api/v1/account/restore':'/api/v1/account/deletion-request')
    assert.equal(options.method,'POST');assert.equal(options.headers['X-PDW-CSRF'],'account-one')
    return Response.json(await pending.promise)
  }
  const status={mode:'auth0',configured:true,authenticated:true,verified:true,csrf:'account-one',
    user:{id:'owner-one',email:'fictional@example.invalid'},account_state:restore?'pending_deletion':'active',
    can_restore:true,delete_after:2000000000,notification_status:'queued',notification_delivery_configured:true}
  const component=renderer({status,onClosed:value=>closed.push(value),
    ...(providerReauthentication?{onReauthenticate:()=>reauthenticated.push(true)}:{}),
    ...(local?{}:{onRestored:()=>restored.push(true)})},AccountLifecycle)
  let tree=component.render()
  if(!restore) {
    control(tree,'input').onChange({target:{value:'DELETE MY ACCOUNT'}})
    tree=component.render()
  }
  control(tree,'button',restore?'Restore account':'Start account deletion').onClick()
  return {component,pending,restored,closed,redirects,reauthenticated}
}
function closeLifecycle(f,reason) {
  if(reason==='unmount')f.component.unmount()
  else if(reason==='invalidation')invalidateSessionContext()
  else {
    setSessionContext(reason==='sign out'?null:'account-two')
    setBearer(reason==='sign out'?null:'account-two-app-token')
  }
}
for(const restore of [true,false]) {
  const action=restore?'restoration':'deletion'
  for(const reason of ['unmount','account change','sign out','invalidation']) {
    test(`late account ${action} has no global effects after ${reason}`,async()=>{
      const f=lifecycleFixture(restore)
      closeLifecycle(f,reason)
      const credentials={...transport().headers}
      f.pending.resolve(restore?{session_token:'replacement-app-token'}:{delete_after:2000000000,notification_status:'queued'})
      await turn()
      assert.deepEqual(transport().headers,credentials)
      assert.deepEqual(f.restored,[]);assert.deepEqual(f.closed,[]);assert.deepEqual(f.redirects,[])
      f.component.unmount()
    })
  }
  test(`current-account ${action} still completes`,async()=>{
    const f=lifecycleFixture(restore)
    f.pending.resolve(restore?{session_token:'replacement-app-token'}:{delete_after:2000000000,notification_status:'queued'})
    await turn()
    if(restore) {
      assert.deepEqual(transport().headers,{Authorization:'Bearer replacement-app-token'})
      assert.deepEqual(f.restored,[true]);assert.deepEqual(f.closed,[])
    } else {
      assert.equal(f.closed.length,1);assert.match(f.closed[0],/Account deletion requested/)
      assert.deepEqual(f.restored,[])
    }
    f.component.unmount()
  })
}
test('a late local restore cannot redirect a replacement account',async()=>{
  const f=lifecycleFixture(true,{local:true})
  closeLifecycle(f,'account change');f.pending.resolve({});await turn()
  assert.deepEqual(f.redirects,[])
  f.component.unmount()
})
test('late lifecycle failures cannot display earlier-account errors',async()=>{
  const f=lifecycleFixture(true)
  closeLifecycle(f,'account change');f.pending.reject(new Error('Earlier account failure'));await turn()
  assert.equal(nodes(f.component.render()).some(node=>node.props?.role==='alert'),false)
  f.component.unmount()
})
test('an earlier-account reauthentication button cannot reopen provider sign-in',async()=>{
  const f=lifecycleFixture(true)
  f.pending.reject(new StorageRequestError('Sign in again.','reauth_required'));await turn()
  const button=control(f.component.render(),'button','Sign in again to continue')
  closeLifecycle(f,'account change');button.onClick()
  assert.deepEqual(f.reauthenticated,[])
  f.component.unmount()
})
test('an earlier-account local sign-in link cancels navigation',async()=>{
  const f=lifecycleFixture(true,{providerReauthentication:false})
  f.pending.reject(new StorageRequestError('Sign in again.','reauth_required'));await turn()
  const link=control(f.component.render(),'a','Sign in again to continue')
  closeLifecycle(f,'sign out')
  let cancelled=false
  link.onClick?.({preventDefault(){cancelled=true}})
  assert.equal(cancelled,true)
  f.component.unmount()
})

function deleteWorkspaceFixture() {
  setSessionContext('account-one');setBearer('account-one-app-token')
  const pending=deferred(),redirects=[]
  globalThis.window={location:{pathname:'/workspace/',assign:url=>redirects.push(url)}}
  globalThis.fetch=async(path,options)=>{
    assert.equal(path,'/api/v1/decisions/owned-record');assert.equal(options.method,'DELETE')
    assert.equal(options.headers['X-PDW-CSRF'],'account-one')
    assert.deepEqual(JSON.parse(options.body),{expected_revision:2,confirmation:'DELETE'})
    await pending.promise
    return new Response(null,{status:204})
  }
  const component=renderer({saved:{id:'owned-record',revision:2,state:{title:'Fictional saved workspace'}},disabled:false},DeleteWorkspace)
  control(component.render(),'input').onChange({target:{value:'DELETE'}})
  control(component.render(),'button','Permanently delete workspace').onClick()
  return {component,pending,redirects}
}
for(const reason of ['unmount','account change','sign out','invalidation']) {
  test(`late workspace deletion cannot redirect after ${reason}`,async()=>{
    const f=deleteWorkspaceFixture()
    closeLifecycle(f,reason);f.pending.resolve();await turn()
    assert.deepEqual(f.redirects,[])
    f.component.unmount()
  })
}
test('current-account workspace deletion still returns to the workspace page',async()=>{
  const f=deleteWorkspaceFixture()
  f.pending.resolve();await turn()
  assert.deepEqual(f.redirects,['/workspace/'])
  f.component.unmount()
})
test('late workspace deletion errors cannot appear in a replacement account',async()=>{
  const f=deleteWorkspaceFixture()
  closeLifecycle(f,'account change');f.pending.reject(new Error('Earlier account failure'));await turn()
  assert.equal(nodes(f.component.render()).some(node=>node.props?.role==='alert'),false)
  f.component.unmount()
})

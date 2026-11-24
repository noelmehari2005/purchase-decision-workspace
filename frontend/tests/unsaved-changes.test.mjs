import test from 'node:test'
import assert from 'node:assert/strict'
import {protectUnsavedChanges,workspaceFingerprint} from '../src/unsavedChanges.ts'

const unload=target=>{
  const event=new Event('beforeunload',{cancelable:true})
  target.dispatchEvent(event)
  return event.defaultPrevented
}
test('untouched/saved pages do not block leaving; dirty pages do, until cleanup',()=>{
  const page=new EventTarget()
  const clean=protectUnsavedChanges(page,false)
  assert.equal(unload(page),false)
  clean()
  const edited=protectUnsavedChanges(page,true)
  assert.equal(unload(page),true)
  // Canceling a browser dialog must not disarm protection for the next attempt.
  assert.equal(unload(page),true)
  edited()
  assert.equal(unload(page),false)
})
test('unmount/account replacement removes only its own listener',()=>{
  const page=new EventTarget()
  const first=protectUnsavedChanges(page,true)
  const second=protectUnsavedChanges(page,true)
  first()
  assert.equal(unload(page),true)
  second()
  assert.equal(unload(page),false)
})
test('save acknowledgement preserves newer edits and an exact undo clears dirtiness',()=>{
  const original={title:'Fictional workspace',plan:{contribution:'150'},records:[]}
  const captured={...original,plan:{contribution:'175'}}
  const whileSaving={...captured,title:'Edited while saving'}
  const acknowledged=workspaceFingerprint(captured)
  assert.notEqual(workspaceFingerprint(whileSaving),acknowledged)
  assert.equal(workspaceFingerprint({...whileSaving,title:captured.title}),acknowledged)
  // A response serializing keys in another order does not manufacture an edit.
  assert.equal(workspaceFingerprint({records:[],plan:{contribution:'175'},title:original.title}),acknowledged)
  assert.notEqual(workspaceFingerprint(original),acknowledged)
})
test('draft edits, unknowns and array changes remain significant',()=>{
  const original={records:[{draft:{ram:''},confirmed:null},{draft:{ram:'8'},confirmed:null}]}
  const zero=structuredClone(original);zero.records[0].draft.ram='0'
  assert.notEqual(workspaceFingerprint(original),workspaceFingerprint(zero))
  assert.notEqual(workspaceFingerprint(original),workspaceFingerprint({records:[...original.records].reverse()}))
})

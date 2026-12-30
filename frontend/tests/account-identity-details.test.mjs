import './react-loader.mjs'
import test from 'node:test'
import assert from 'node:assert/strict'
import {createElement} from 'react'
import {renderToStaticMarkup} from 'react-dom/server'
const {default:AccountIdentityDetails}=await import('../src/AccountIdentityDetails.tsx')
const session={mode:'auth0',configured:true,authenticated:true,verified:true,account_state:'active',user:{id:'user_fixture-principal-a',email:'same@example.com'},csrf:'SECRET-CSRF',session_token:'SECRET-SESSION',id_token:'SECRET-ID-TOKEN',access_token:'SECRET-ACCESS'}
const render=status=>renderToStaticMarkup(createElement(AccountIdentityDetails,{status}))
test('account details show only the current server principal, not credentials or roles',()=>{
 const html=render(session)
 assert.match(html,/value="user_fixture-principal-a"/);assert.match(html,/readOnly=""/);assert.match(html,/does not grant review or publishing permissions/)
 assert.ok(!html.includes('SECRET'));assert.ok(!html.includes('same@example.com'))
})
test('matching emails do not merge account details and new sessions do not change the identifier',()=>{
 assert.ok(render({...session,user:{...session.user,id:'user_fixture-principal-b'}}).includes('user_fixture-principal-b'))
 assert.ok(!render({...session,user:{...session.user,id:'user_fixture-principal-b'}}).includes('user_fixture-principal-a'))
 assert.ok(render({...session,csrf:'different'}).includes('user_fixture-principal-a'))
})
test('unverified, signed-out, local, incomplete and restricted accounts show no identifier',()=>{
 for(const status of [null,{...session,mode:'local'},{...session,authenticated:false},{...session,verified:false},{...session,account_state:'pending_deletion'},{...session,csrf:''},{...session,user:undefined}])assert.equal(render(status),'')
})
test('server identity text is escaped and cannot become executable markup',()=>{
 const html=render({...session,user:{...session.user,id:'<script>attack</script>'}})
 assert.ok(!html.includes('<script>'));assert.match(html,/&lt;script&gt;/)
})

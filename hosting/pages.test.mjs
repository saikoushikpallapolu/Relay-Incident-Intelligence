import assert from 'node:assert/strict'
import test from 'node:test'
import gateway from './pages.mjs'

test('Level 02 controls plan routes, forwards identity, and limits download types', async t => {
  const origin = 'https://example.test'
  const plan = '/api/plans/PLAN-012345ABCDEF'
  const config = { GATEWAY: 'local' }
  const headers = { Cookie: '__Host-investigation=' + 'a'.repeat(32), Authorization: 'Bearer fixture', Origin: origin }
  const call = (path, method='GET', extra={}) => gateway.fetch(new Request(origin+path, {
    method, headers: {...headers,...extra}, ...(method==='POST' ? {body:'{}'} : {})
  }),config)
  let type = 'text/markdown'
  const upstream = t.mock.method(globalThis, 'fetch', async (_, opts) => {
    assert.equal(opts.headers.Authorization, headers.Authorization)
    return new Response('{}',{headers:{'Content-Type':type}})
  })
  const md = await call(plan+'/export/md')
  assert.equal(md.status,200)
  assert.equal(md.headers.get('content-disposition'),'attachment; filename="PLAN-012345ABCDEF.md"')
  type = 'text/html'
  assert.equal((await call(plan+'/export/md')).status,502)
  type = 'application/json'
  for (const path of [plan,plan+'/events/2',plan+'/export/json','/api/runs/INC-0011223344/plans']) {
    assert.equal((await call(path)).status,200)
  }
  const json = {'Content-Length':'2','Content-Type':'application/json'}
  for (const path of [plan+'/decisions','/api/runs/'+'b'.repeat(20)+'/plans','/api/ingest','/api/replay']) {
    assert.equal((await call(path,'POST',json)).status,200)
  }
  const count = upstream.mock.callCount()
  assert.equal((await call(plan+'/decisions','GET')).status,403)
  assert.equal((await call(plan+'/decisions','POST',{...json,Origin:'https://other.test'})).status,403)
  assert.equal((await call(plan+'/execute','POST',json)).status,403)
  assert.equal((await call(plan,'GET',{Cookie:''})).status,401)
  assert.equal(upstream.mock.callCount(),count)
})

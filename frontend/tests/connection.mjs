import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { test } from 'node:test'
import { offline, controllerFetch, checkConnection, monitorConnection } from '../src/lib/connection.js'

test('all UI requests use the shared connection handling', () => {
  const root = fileURLToPath(new URL('../src/', import.meta.url))
  for (const name of readdirSync(root, { recursive: true })) {
    if (!/\.(js|vue)$/.test(name) || name === join('lib', 'connection.js')) continue
    assert.doesNotMatch(readFileSync(join(root, name), 'utf8'), /\bfetch\s*\(/, name)
  }
})

test('one probe, reads resume, writes are never replayed', async t => {
  const original = globalThis.fetch
  globalThis.window = new EventTarget()
  globalThis.document = new EventTarget()
  let up = false, probes = 0, writes = 0, resumed = 0
  const close = monitorConnection(async () => { resumed++; return true })
  t.after(() => {
    close()
    globalThis.fetch = original
    delete globalThis.document
    delete globalThis.window
  })
  globalThis.fetch = async (url, options) => {
    if (url === '/health') probes++
    if (options?.method === 'POST') writes++
    if (!up) throw new TypeError('Network failure')
    if (url === '/health') return Response.json({ mode: 'shared-central-python' })
    return new Response(null, { status: url.endsWith('/missing') ? 404 : 200 })
  }
  const tasks = controllerFetch('/api/tasks')
  const executions = controllerFetch('/api/executions')
  await assert.rejects(controllerFetch('/api/run', { method: 'POST' }), /操作结果未确认/)
  assert.equal(probes, 1)
  assert.ok(offline.value)
  await assert.rejects(controllerFetch('/api/save', { method: 'POST' }), /未提交/)
  const token = new AbortController()
  const stale = controllerFetch('/api/stale', { signal: token.signal })
  token.abort()
  await assert.rejects(stale, { name: 'AbortError' })
  up = true
  await checkConnection()
  assert.ok((await tasks).ok && (await executions).ok)
  assert.equal(writes, 1)
  assert.equal(resumed, 1)
  assert.equal((await controllerFetch('/api/missing')).status, 404)
  assert.equal(probes, 2)
  assert.equal(offline.value, false)
})

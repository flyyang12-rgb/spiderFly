import assert from 'node:assert/strict'
import { fileURLToPath } from 'node:url'
import { test } from 'node:test'
import { createServer } from 'vite'
import { ref } from 'vue'

const root = fileURLToPath(new URL('../', import.meta.url))
const server = await createServer({ root, configFile: false, logLevel: 'error', server: { middlewareMode: true } })
const originalFetch = globalThis.fetch
const { createTasksState, useTasks } = await server.ssrLoadModule('/src/features/tasks/useTasks.js')
const conflict = () => new Response(JSON.stringify({ detail: '任务已被其他伙伴修改，请刷新后重试' }), { status: 409 })
const json = (value) => new Response(JSON.stringify(value), { status: 200 })

function fixture(respond) {
  const state = createTasksState(), calls = [], notices = []
  const me = ref({ id: 1 }), saving = ref(false)
  const task = { id: 7, app_id: 8, version: 1, name: '合成任务', description: '原说明',
    timeout_seconds: 600, enabled: true, notify_on_success: false, notify_on_failure: false,
    failure_screenshot: false, target_host_id: null, trigger_type: 'daily', trigger_config: { time: '09:30' } }
  globalThis.fetch = async (url, options = {}) => {
    if (url === '/api/hosts') return json([])
    const call = { method: options.method || 'GET', body: options.body ? JSON.parse(options.body) : null }
    calls.push(call)
    return respond(call, calls, task)
  }
  const actions = useTasks({ ...state, me, saving, isAdmin: ref(true),
    taskIsActive: () => false, loadAll: async () => {}, showToast: (...args) => notices.push(args) })
  actions.openEdit(task)
  state.taskForm.description = '尚未保存的说明'
  state.taskForm.daily_time = '09:45'
  return { ...state, ...actions, me, saving, calls, notices, task }
}

try {
  await test('unchanged revision saves with one request', async () => {
    const f = fixture(() => json({}))
    await f.saveTask()
    assert.equal(f.calls.length, 1)
    assert.equal(f.calls[0].body.description, '尚未保存的说明')
    assert.equal(f.taskModalOpen.value, false)
  })
  await test('code activation refreshes the revision and retains unsaved settings', async () => {
    const f = fixture((call, calls, task) => calls.length === 1 ? conflict()
      : call.method === 'GET' ? json([{ ...task, version: 2, script_path: 'synthetic-v2.py' }]) : json({}))
    await f.saveTask()
    assert.deepEqual(f.calls.map(c => c.method), ['PATCH', 'GET', 'PATCH'])
    assert.equal(f.calls[2].body.version, 2)
    assert.equal(f.calls[2].body.description, '尚未保存的说明')
    assert.deepEqual(f.calls[2].body.trigger_config, { time: '09:45' })
    assert.equal(f.taskModalOpen.value, false)
    assert.equal(f.notices.at(-1)[0], 'success')
  })
  const externalChanges = {
    name: '他人改名', description: '他人说明', app_id: 9, timeout_seconds: 1200,
    enabled: false, notify_on_success: true, notify_on_failure: true, failure_screenshot: true,
    target_host_id: 2, trigger_type: 'weekly', trigger_config: { time: '10:00' },
  }
  for (const [field, value] of Object.entries(externalChanges)) {
    await test(`concurrent ${field} change is never overwritten`, async () => {
      const f = fixture((call, calls, task) => call.method === 'PATCH' ? conflict() : json([{ ...task, version: 3, [field]: value }]))
      await f.saveTask()
      assert.equal(f.calls.filter(c => c.method === 'PATCH').length, 1)
      assert.equal(f.taskModalOpen.value, true)
      assert.equal(f.taskForm.description, '尚未保存的说明')
      assert.equal(f.notices.at(-1)[1], '这项任务已被其他人修改')
    })
  }
  await test('a second concurrent update is not retried again', async () => {
    const f = fixture((call, calls, task) => call.method === 'GET' ? json([{ ...task, version: 2 }]) : conflict())
    await f.saveTask()
    assert.deepEqual(f.calls.map(c => c.method), ['PATCH', 'GET', 'PATCH'])
    assert.equal(f.taskModalOpen.value, true)
    assert.equal(f.taskForm.daily_time, '09:45')
  })
  await test('other conflicts do not refresh or retry', async () => {
    const f = fixture(() => new Response(JSON.stringify({ detail: '任务正在运行' }), { status: 409 }))
    await f.saveTask()
    assert.equal(f.calls.length, 1)
    assert.equal(f.taskModalOpen.value, true)
  })
  await test('a response from a previous session cannot retry or close the editor', async () => {
    let release
    const f = fixture(() => new Promise(resolve => { release = resolve }))
    const saving = f.saveTask()
    f.resetTaskSession()
    release(conflict())
    await saving
    assert.equal(f.calls.length, 1)
    assert.equal(f.notices.length, 0)
    assert.equal(f.saving.value, false)
  })
} finally {
  globalThis.fetch = originalFetch
  await server.close()
}

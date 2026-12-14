import assert from 'node:assert/strict'
import { test } from 'node:test'
import { createServer } from 'vite'
import { fileURLToPath } from 'node:url'

const server = await createServer({ root: fileURLToPath(new URL('../', import.meta.url)), configFile: false, logLevel: 'error', server: { middlewareMode: true, hmr: false } })
try {
  const { actualRunTime, todayPlan, runResult, taskKey, conversationLink, rejudgeState } = await server.ssrLoadModule('/src/features/localAutomations/useLocalAutomations.js')
  const now = new Date(2026, 11, 3, 0, 0), later = new Date(2026, 11, 3, 9, 30).toISOString()
  await test('manual rejudge stays disabled until eligible and while either request or judgment is pending', () => {
    const task = { id: '1', source_id: 'qoder-cn', can_rejudge: true }
    assert.equal(rejudgeState(task).disabled, false)
    assert.equal(rejudgeState({ ...task, can_rejudge: false, rejudge_hint: '尚无运行记录' }).hint, '尚无运行记录')
    assert.equal(rejudgeState({ ...task, can_rejudge: false }).disabled, true)
    assert.equal(rejudgeState(task, taskKey(task)).label, '判断中…')
    assert.equal(rejudgeState(task, taskKey({ ...task, id: 'other' })).disabled, true)
    assert.equal(rejudgeState({ ...task, evaluation: { judging: true } }).disabled, true)
    assert.equal(rejudgeState({ ...task, evaluation: { judging: true } }).label, '判断中…')
  })
  await test('actual run time never substitutes the next scheduled occurrence', () => {
    assert.equal(actualRunTime({ next_run_at: later }).value, '尚未运行')
    const started = '2026-12-03T03:13:00Z', finished = '2026-12-03T03:15:00Z'
    assert.equal(actualRunTime({ latest_run: { started_at: started, finished_at: finished }, next_run_at: later }).datetime, '2026-12-03T03:13:00.000Z')
    assert.equal(actualRunTime({ latest_run: { finished_at: finished } }).label, '完成时间')
    assert.equal(actualRunTime({ latest_run: { started_at: 'bad' }, next_run_at: later }).value, '时间未提供')
    assert.equal(actualRunTime({ last_run_at: started }).datetime, '2026-12-03T03:13:00.000Z')
  })
  await test('details retain the latest judged run even when it is not todays run', () => {
    const task = { enabled: true, next_run_at: later, latest_run: { started_at: new Date(2026, 11, 2, 9).toISOString(), state: { kind: 'success' } }, evaluation: { kind: 'success', label: '正常', hint: '简报已生成，包含所需三项内容。', provider: 'DeepSeek' } }
    assert.equal(todayPlan(task, now).label, '今日未开始')
    assert.equal(runResult(task).label, '成功')
    assert.equal(runResult(task).hint, '简报已生成，包含所需三项内容。')
    assert.equal(runResult({ ...task, sync_error: true }).label, '待同步')
    assert.equal(runResult({ latest_run: null }).label, '未开始')
  })
  await test('a daily plan appears as not started at the beginning of the day, without a run', () => {
    assert.equal(todayPlan({ enabled: true, next_run_at: later, latest_run: null }, now).label, '今日未开始')
  })
  await test('overdue schedule without evidence is not a failed execution', () => {
    const state = todayPlan({ enabled: true, next_run_at: later }, new Date(2026, 11, 3, 10))
    assert.equal(state.kind, 'review')
    assert.notEqual(state.kind, 'failed')
  })
  await test('running record takes precedence over a later planned occurrence', () => {
    assert.equal(todayPlan({ enabled: true, next_run_at: later, latest_run: { started_at: now.toISOString(), state: { kind: 'running' } } }, now).kind, 'running')
  })
  await test('pause, unknown state and unknown next occurrence stay distinct', () => {
    assert.equal(todayPlan({ enabled: false }, now).label, '已暂停')
    assert.equal(todayPlan({ enabled: null }, now).label, '待确认')
    assert.equal(todayPlan({ enabled: true }, now).label, '待确认')
  })
  await test('task identity includes the Harness source', () => {
    assert.notEqual(taskKey({ source_id: 'codex', id: '1' }), taskKey({ source_id: 'qoder-cn', id: '1' }))
  })
  await test('conversation links target the exact original Harness and run session', () => {
    const viewer = { can_open_local_apps: true }
    assert.equal(conversationLink({ source_id: 'qoder-cn', family: 'qoder', latest_run: { session_id: 'run-A' } }, viewer).url, null)
    assert.equal(conversationLink({ source_id: 'codex', family: 'codex', latest_run: { session_id: 'thread-B' } }, viewer).url, 'codex://threads/thread-B')
  })
  await test('unavailable, remote and unverified conversations never become desktop links', () => {
    const task = { source_id: 'codex', family: 'codex', latest_run: { session_id: 'run-A' } }
    assert.equal(conversationLink(task, { can_open_local_apps: false }).url, null)
    assert.equal(conversationLink(task).url, null)
    assert.equal(conversationLink({ ...task, latest_run: null }, { can_open_local_apps: true }).url, null)
    assert.equal(conversationLink({ ...task, source_id: 'deepseek-harness', family: 'deepseek' }, { can_open_local_apps: true }).url, null)
    assert.equal(conversationLink({ ...task, source_id: 'qoder' }, { can_open_local_apps: true }).url, null)
    assert.equal(conversationLink({ ...task, latest_run: { session_id: 'run?other=1' } }, { can_open_local_apps: true }).url, null)
  })
  await test('today completion and failure take precedence over a later same-day plan', () => {
    for (const [kind, label] of [['success', '今日已完成'], ['failed', '今日失败'], ['review', '今日待确认']]) {
      const task = { enabled: true, next_run_at: later, latest_run: { started_at: now.toISOString(), state: { kind } } }
      assert.equal(todayPlan(task, now).label, label)
    }
  })
  await test('yesterday success is not presented as today completion', () => {
    const task = { enabled: true, next_run_at: later, latest_run: { started_at: new Date(2026, 11, 2, 12).toISOString(), state: { kind: 'success' } } }
    assert.equal(todayPlan(task, now).label, '今日未开始')
    assert.equal(todayPlan({ enabled: false, raw_status: 'ended' }, now).label, '已结束')
  })
  await test('account chat links work before first run and across LAN viewers', () => {
    const task = { source_id: 'codex', origin: 'account', conversation: { type: 'chatgpt', id: '10000000-0000-0000-0000-000000000001' } }
    assert.equal(conversationLink(task, { can_open_local_apps: false }).url, 'https://chatgpt.com/c/10000000-0000-0000-0000-000000000001')
    assert.equal(conversationLink({ ...task, conversation: { type: 'chatgpt', id: '../../private' } }).url, null)
    assert.equal(todayPlan({ enabled: true, next_run_at: new Date(2026, 11, 5, 16).toISOString() }, now).label, '未开始')
  })
  await test('semantic verdict replaces completion while uncertainty and failed sync stay explicit', () => {
    const task = { enabled: true, latest_run: { started_at: now.toISOString(), state: { kind: 'success' } } }
    for (const [kind, label] of [['success', '正常'], ['failed', '异常'], ['unknown', '待确认']]) {
      assert.equal(todayPlan({ ...task, evaluation: { kind, label } }, now).label, '今日' + label)
    }
    assert.equal(todayPlan({ ...task, sync_error: true, evaluation: { kind: 'success', label: '正常' } }, now).label, '待同步')
  })
  await test('a run crossing midnight uses the finish date or stays running', () => {
    const task = { enabled: true, latest_run: { started_at: new Date(2026, 11, 2, 23).toISOString(), finished_at: now.toISOString(), state: { kind: 'success' } }, evaluation: { kind: 'success', label: '正常' } }
    assert.equal(todayPlan(task, now).label, '今日正常')
    assert.equal(todayPlan({ ...task, latest_run: { ...task.latest_run, state: { kind: 'running' } } }, now).label, '运行中')
  })
  await test('a one-off ended plan still shows the latest actual outcome today', () => {
    const task = { enabled: false, raw_status: 'ended', latest_run: { started_at: now.toISOString(), state: { kind: 'finished' } }, evaluation: { kind: 'success', label: '正常' } }
    assert.equal(todayPlan(task, now).label, '今日正常')
    assert.equal(todayPlan({ ...task, latest_run: { started_at: null, delivered_at: now.toISOString(), state: { kind: 'review' } }, evaluation: { kind: 'unknown', label: '待确认' } }, now).label, '今日待确认')
  })
  const { splitTables, projectUrl, watchRow, watchRows, codexRow, period, contextText, plainText, planLabel } = await server.ssrLoadModule('/src/features/localAutomations/watches.js')
  const { folderTables } = await server.ssrLoadModule('/src/features/localAutomations/folderTables.js')
  await test('project paths are encoded without injecting a prompt and table names deduplicate', () => {
    const path = 'D:/项目/订单 & 退款'
    const url = new URL(projectUrl(path))
    assert.equal(url.searchParams.get('path'), path)
    for (const invalid of ['D:/', '../other', 'D:/work/../project', '//network/path', 'https://example.org', 'D:/x?prompt=abc'])
      assert.equal(projectUrl(invalid), '')
    assert.equal(url.searchParams.size, 1)
    assert.deepEqual(splitTables('订单，退款、订单'), ['订单','退款'])
    assert.equal(period('工作日'), '每周')
    assert.equal(period('单次'), '不定时')
  })
  await test('distinct times retain their own status and unassigned cloud errors stay visible', () => {
    const w = { origin:'cloud', id:1, latest:{state:'failed'}, failures:1, plans:[{frequency:'每日'}, {frequency:'每周'}] }
    assert.equal(watchRows(w,true)[0].failures,1)
    w.plans[0].clock = '11:00'
    w.plans[1] = {frequency:'每周',clock:'16:30',latest:w.latest,failures:1}
    const [am,pm] = watchRows(w,true)
    assert.deepEqual(am.periods,['每日'])
    assert.equal(am.clock,'11:00')
    assert.equal(am.state.label,'未匹配')
    assert.equal(pm.state.label,'失败')
    assert.notEqual(am.key,pm.key)
    assert.equal(codexRow({source_id:'codex',frequency:'每日',next_run_at:'2026-12-13T16:04:00Z'},{}).clock,'00:04')
  })
  await test('mixed cadences keep today’s failure count after recovery', () => {
    const row = watchRow({ id:1, latest:{state:'success'}, failures:2, plans:[{frequency:'每日'},{frequency:'每周'}] }, true)
    assert.equal(row.state.label, '成功')
    assert.deepEqual(row.periods, ['每日','每周'])
    assert.equal(row.failures, 2)
    assert.match(contextText({ name:'测试', app_uuid:'uuid', tables:[] }, {job_uuid:'run'},[{text:'异常原因'}]), /异常原因/)
  })
  await test('display names and error summaries omit technical identifiers', () => {
    const id = 'e5069754-7413-4323-a589-9901d0101161'
    assert.equal(plainText('请求失败 (UUID: ' + id + ')'), '请求失败')
    assert.equal(planLabel({frequency:'每月', rule:'0 0 8 1 * ?', name:'汇总'}), '每月 1 日 08:00 · 汇总')
    assert.equal(planLabel({frequency:'每日', rule:'*/15 * * * *',name:'轮询'}),'每日 · 轮询')
    const text = contextText({name:'汇总', app_uuid:id, tables:[]},{job_uuid:id},[{text:'下载失败，运行 UUID：'+id}])
    assert.match(text,/下载失败/)
    assert.ok(!text.includes(id) && !text.includes('UUID'))
  })
  await test('folder preview prefers AGENTS and never executes code', async () => {
    const doc = { webkitRelativePath:'订单/AGENTS.md', size:41, text:async () => '涉及表：订单、退款、订单。' }
    const code = { webkitRelativePath:'订单/code/main.py',size:42,name:'main.py',text:async () => 'INSERT INTO fact_orders (id) VALUES(1)' }
    assert.deepEqual((await folderTables([doc,code],'D:/订单')).tables, ['订单','退款'])
    doc.text = async () => '涉及表：待确认'
    assert.deepEqual((await folderTables([doc,code],'D:/订单')).tables, ['fact_orders'])
    doc.text = async () => '涉及表：不涉及'
    assert.deepEqual((await folderTables([doc,code],'D:/订单')).tables, [])
  })
} finally { await server.close() }

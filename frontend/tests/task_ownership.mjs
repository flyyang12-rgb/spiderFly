import { test } from 'node:test'
import assert from 'node:assert/strict'
import { shortNextRun, taskListName, taskOwnerKey, taskOwnerName } from '../src/lib/format.js'
import { taskListTime } from '../src/lib/today.js'

const task = { name: '每日_商品评价', enabled: true, trigger_type: 'daily', trigger_config: { time: '07:00' } }

test('旧任务按创建人筛选，待分配和已转交的任务不回退到创建人', () => {
  const legacy = { created_by: 4, created_by_name: '创建者' }
  assert.equal(taskOwnerKey(legacy), 'user:4')
  assert.equal(taskOwnerName(legacy), '创建者')
  assert.equal(taskOwnerKey({ ...legacy, owner_id: 5 }), 'user:5')
  assert.equal(taskOwnerKey({ ...legacy, owner_id: null }), 'legacy')
  assert.equal(taskOwnerName({ ...legacy, owner_id: null }), '待分配')
})

test('列表与详情保留完整任务名称，不截掉每日前缀', () => {
  assert.equal(taskListName(task), '每日_商品评价')
  assert.equal(taskListName({ ...task, trigger_type: 'weekly' }), '每日_商品评价')
  assert.equal(taskListName({ ...task, name: '每日_' }), '每日_')
  assert.equal(task.name, '每日_商品评价')
})

test('按北京时间统一以日期+时刻显示下次执行，跨年保留年份', () => {
  const now = Date.parse('2026-12-31T15:59:59Z')
  const plan = { ...task, next_run_at: '2026-12-31T23:00:00Z' }
  assert.equal(shortNextRun(plan, now), '2027-01-01 07:00')
  assert.equal(shortNextRun(plan, now + 2000), '01-01 07:00')
  assert.equal(shortNextRun({ ...plan, trigger_type: 'weekly' }, now), '2027-01-01 07:00')
  assert.equal(shortNextRun({ ...plan, trigger_type: 'monthly' }, now + 2000), '01-01 07:00')
  assert.equal(shortNextRun({ ...plan, trigger_type: 'manual' }, now), '')
  assert.equal(shortNextRun({ ...plan, enabled: false }, now), '')
})

test('实际开始和计划同一分钟且定时成功才省略重复时间', () => {
  const time = '2026-12-22T07:00:17+08:00'
  const entry = { success: true, time, run: { trigger_source: 'schedule', started_at: time } }
  assert.equal(taskListTime(task, entry), '')
  assert.equal(taskListTime(task, { ...entry, success: false }), '07:00')
  assert.equal(taskListTime(task, { ...entry, run: { ...entry.run, trigger_source: 'manual' } }), '07:00')
  assert.equal(taskListTime(task, { ...entry, time: '2026-12-22T07:02:00+08:00' }), '07:02')
})

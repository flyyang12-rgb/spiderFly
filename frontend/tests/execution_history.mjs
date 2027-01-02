import { test } from 'node:test'
import assert from 'node:assert/strict'
import { formatHistoryDuration, formatMaintenanceTimings } from '../src/lib/format.js'
import { emptyHistoryFilters, historyDates } from '../src/features/executions/historyFilters.js'
import { localErrorLog, missingReason, remoteLogBlocks } from '../src/features/executions/runLog.js'

test('运行记录区分未知和零耗时，短耗时保留毫秒，较长耗时自动进位', () => {
  for (const [ms, text] of [
    [null, '—'], [0, '0 秒'], [125, '0.125 秒'], [59999, '59.999 秒'],
    [60000, '1 分钟'], [74000, '1分14秒'], [119990, '2 分钟'],
    [600000, '10 分钟'], [3599999, '1 小时'], [3660000, '1时1分'],
  ]) assert.equal(formatHistoryDuration(ms), text)
})

test('维护耗时保留阶段顺序和零值，跳过旧接口缺失值和异常值', () => {
  for (const legacy of [null, undefined, {}, '12', []]) assert.equal(formatMaintenanceTimings(legacy), '')
  assert.equal(formatMaintenanceTimings([
    { label: '排队', seconds: 12 }, null, {}, { label: ' ', seconds: 4 },
    { label: '排错', seconds: 95 }, { label: '未结束', seconds: null }, { label: '无效', seconds: -1 },
    { label: '校验', seconds: 0 }, { label: '无效', seconds: Infinity }, { label: '重跑', seconds: 48 },
  ]), '排队 12秒 · 排错 1分35秒 · 校验 0秒 · 重跑 48秒')
})

test('按北京时间计算今天、昨天和近七天，跨月跨年自动更新', () => {
  const midnight = Date.parse('2027-01-01T00:00:00+08:00')
  const dates = (dateRange, now = midnight) => historyDates({ dateRange }, now)
  assert.deepEqual(dates('today', midnight - 1), dates('yesterday'))
  assert.deepEqual(dates('yesterday'), { date_from: '2026-12-31', date_to: '2026-12-31' })
  assert.deepEqual(dates('today'), { date_from: '2027-01-01', date_to: '2027-01-01' })
  assert.deepEqual(dates('week'), { date_from: '2026-12-26', date_to: '2027-01-01' })
})

test('自定义同日筛选保持原日期，全部日期清除旧范围', () => {
  const range = { date_from: '2026-12-12', date_to: '2026-12-12' }
  const later = Date.parse('2026-12-13T12:00:00+08:00')
  assert.deepEqual(historyDates({ ...range, dateRange: 'custom' }, later), range)
  assert.deepEqual(historyDates({ ...emptyHistoryFilters(), ...range }, later), { date_from: '', date_to: '' })
})

test('远程事件分片先合并，保留原始输出，只去掉重复的结束事件和摘要', () => {
  const events = [
    { seq: 1, kind: 'stderr', text: '第 2 次：读取' },
    { seq: 2, kind: 'stderr', text: '失败\r\n' },
    { seq: 3, kind: 'finished', status: 'failed', text: '读取失败' },
  ]
  const blocks = remoteLogBlocks(events)
  assert.equal(blocks.length, 1)
  assert.equal(blocks[0].text, '第 2 次：读取失败\r\n')
  assert.equal(missingReason('读取失败', blocks), '')
  assert.equal(events[0].text, '第 2 次：读取')
})

test('不同原因、独立重试和唯一的错误摘要仍保留', () => {
  const blocks = remoteLogBlocks([
    { seq: 1, kind: 'stderr', text: '重试\n重试\n' },
    { seq: 2, kind: 'finished', status: 'failed', text: '超时' },
  ])
  assert.deepEqual(blocks.map(block => block.text), ['重试\n重试\n', '超时'])
  assert.equal(missingReason('超时', blocks), '')
  assert.equal(missingReason('超时', [{ text: '未超时' }]), '超时')
  assert.equal(missingReason('未能准备环境', []), '未能准备环境')
})

test('主控超时原因和脚本错误均可见，避免重复输出', () => {
  const error_message = '运行超过任务设置的 60 秒，已终止'
  const run = { status: 'timeout', error_message, stderr: 'WARNING\n' }
  assert.equal(localErrorLog(run), error_message + '\nWARNING\n')
  assert.equal(localErrorLog({ ...run, stderr: error_message + '\n' }), error_message + '\n')
  assert.equal(localErrorLog({ ...run, stdout: error_message }), run.stderr)
  assert.equal(localErrorLog(run, error_message), run.stderr)
})

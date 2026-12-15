import { test } from 'node:test'
import assert from 'node:assert/strict'
import { activityGroups, automationEntry, latestRuns, pythonEntry, scheduleCaption, todaySummary, watchTime } from '../src/lib/today.js'
import { descriptionFields, formatDescription, taskDescription } from '../src/features/taskCenter/taskDescription.js'

const day = '2026-12-14'
test('时间轴只省略相同的计划时刻，保留错峰、间隔和跨日规则', () => {
  const caption = schedule => scheduleCaption({ type:'Python', schedule }, day + 'T06:00:00Z')
  assert.equal(caption('每天 14:00'), 'Python · 每天')
  assert.equal(caption('每天 13:55'), 'Python · 每天 13:55')
  assert.equal(caption('结束后间隔 10 分钟'), 'Python · 结束后间隔 10 分钟')
  assert.equal(caption('每月最后一天 14:00'), 'Python · 每月最后一天')
  assert.equal(caption('—'), 'Python')
})
test('今日动态按显示的运行时间升序，两个来源独立翻页，完成记录默认展示最新一页', () => {
  const list = (target, n) => Array.from({length:n}, (_,key) => ({
    target, key, time: day + 'T08:' + String(key).padStart(2,'0') + ':00+08:00',
    end: day + 'T10:' + String(59-key).padStart(2,'0') + ':00+08:00',
  })).reverse()
  const tasks = list('tasks', 13)
  const rows = [...tasks, ...list('local-automations', 8)]
  const keys = group => group.items.map(item => item.key)
  assert.deepEqual(activityGroups([], {}, true), [])
  assert.deepEqual(activityGroups(rows, {}, true).map(keys), [[11,12], [6,7]])
  assert.deepEqual(activityGroups(rows, {tasks:6}, true).map(keys), [[9,10], [6,7]])
  assert.deepEqual(activityGroups(rows, {}, false).map(keys), [[0,1], [0,1]])
  assert.deepEqual(activityGroups(tasks, {}, true).map(keys), [[9,10,11,12]])
  assert.deepEqual(activityGroups([...tasks,...list('local-automations',1)], {}, true).map(keys), [[10,11,12], [0]])
  for (const recent of [true,false]) {
    const result = []
    for (let page=1; page<=7; page++) {
      const [group] = activityGroups(rows, {tasks:page}, recent)
      result.push(...keys(group))
    }
    assert.deepEqual(result, Array.from({length:13}, (_,i) => i))
    assert.equal(activityGroups(rows, {tasks:99}, recent)[0].page, 7)
  }
})
const now = Date.parse(day + 'T10:30:00+08:00')
const task = { id:1, name:'任务', trigger_type:'daily', enabled:true, trigger_config:{time:'09:00'} }
const row = { name:'应用', key:'cloud:1', time:'2026-12-14T09:00:00+08:00', clock:'09:00',
  state:{kind:'success',label:'成功'}, watch:{plans:[{frequency:'每日'}]}, failures:1 }

test('今日汇总单列进行中，取消和停止不计为待运行或异常', () => {
  const entries = ['running', 'pending', 'preparing', 'stopping', 'cancelled', 'uncertain']
    .map(status => pythonEntry(task, { status, time: row.time }, day))
  entries.push(...['running', 'stopped'].map(kind => automationEntry({ ...row, state: { kind } }, day)))
  const result = todaySummary(entries, now)
  assert.equal(result.active.length, 8)
  assert.equal(result.inProgress.length, 5)
  assert.equal(result.remaining, 2)
  assert.equal(result.issues.length, 1)
  assert.equal(result.pending.length, 0)
})

test('按北京时间排除昨天和明天，按实际时刻比较主控与远程结果', () => {
  const list = [
    { task_id:1, kind:'local',id:99,status:'failed',started_at:'2026-12-13T16:00:00Z' },
    { task_id:1, kind:'remote',id:2,status:'success',started_at:'2026-12-13T16:00:01Z' },
    { task_id:2,id:1,status:'failed',started_at:'2026-12-13T15:59:59Z' },
    { task_id:3,id:3,status:'timeout',created_at:'2026-12-14T16:00:00Z' },
  ]
  for (const input of [list,[...list].reverse()]) {
    const runs = latestRuns(input,day)
    assert.equal(runs.size,1)
    const result = pythonEntry(task,runs.get(1),day)
    assert.ok(result.success && !result.issue)
  }
})

test('今日重跑成功后清除异常，失败和超时各计一项', () => {
  const success = automationEntry(row,day)
  assert.ok(success.success && !success.issue)
  const old = automationEntry({...row, time:'2026-12-12T08:00:00Z',state:{kind:'failed'}},day)
  assert.ok(!old.time && !old.issue)
  for (const status of ['failed','timeout']) {
    const python = pythonEntry(task,{status,time:row.time},day)
    const summary = todaySummary([python,success],now)
    assert.equal(summary.issues.length,1)
    assert.equal(summary.completed.length,1)
    assert.equal(summary.pending.length,0)
  }
})

test('停用、手动和非当天的计划不凑数，当天已运行的手动任务保留', () => {
  const manual = {...task, trigger_type:'manual'}
  const rows = [{...task, enabled:false},manual,{...task,trigger_type:'weekly',trigger_config:{weekdays:[2]}},
    {...task,trigger_type:'monthly',trigger_config:{day:'last'}},task].map(t=>pythonEntry(t,null,day))
  rows.push(pythonEntry(manual,{status:'success',time:row.time},day))
  const summary = todaySummary(rows,now)
  assert.equal(summary.active.length,2)
  assert.equal(summary.pending.length,1)
  assert.equal(summary.completed.length,1)
})

test('只展示当天后续时刻，周月计划缺少日期时不推算', () => {
  const at = plan => watchTime({...row,watch:{plans:[plan]}},day)
  assert.equal(at({frequency:'每周'}), undefined)
  assert.equal(at({frequency:'每日',enabled:false}),undefined)
  assert.equal(at({frequency:'每月',rule:'0 0 9 15 * ?'}),undefined)
  assert.ok(at({frequency:'每周',rule:'0 0 9 ? * MON'}))
  assert.ok(at({frequency:'每月',rule:'0 0 9 14 * ?'}))
  const entries = ['10:00','17:00','13:00','12:00','16:00'].map(clock=>automationEntry({...row,clock,time:null},day))
  assert.deepEqual(todaySummary(entries,now).upcoming.map(e=>e.next.slice(11,16)),['12:00','13:00','16:00'])
})

test('项目目录和关联数据字段兼容旧说明，保留完整路径和入库表标记', () => {
  const note = '项目目录　D:\\部门\\Project_15_抓取\n关联数据　db.orders\n定时计划　每天7点采集订单'
  assert.deepEqual(taskDescription(note).tables,['db.orders'])
  const fields = descriptionFields(note)
  assert.equal(fields.project,'D:\\部门\\Project_15_抓取')
  assert.equal(fields.tables,'db.orders')
  assert.ok(fields.purpose.includes('每天7点采集订单'))
  const saved = formatDescription({...fields,tables:'db.orders,db.items'})
  assert.equal(descriptionFields(saved).project,fields.project)
  assert.deepEqual(taskDescription(saved).tables,['db.orders','db.items'])
  const standard = '每天 7 点采集昨日订单\n入库表'
  assert.equal(formatDescription(descriptionFields(standard)),standard)
})

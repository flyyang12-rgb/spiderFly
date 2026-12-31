import { test } from 'node:test'
import assert from 'node:assert/strict'
import { failureText, activityGroups, automationEntry, latestRuns, pythonEntry, resolutionKey, scheduleCaption, todaySummary, watchTime } from '../src/lib/today.js'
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
  assert.deepEqual(activityGroups(rows, {}, true).map(g => g.name), ['Python 任务', '影刀看板'])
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

test('取消重跑保留同日最近一次异常和原处理标记，后续成功或运行中不回退', () => {
  const at = (id, status) => ({ task_id:1, kind:'local', id, status, started_at:`${day}T0${id}:00:00+08:00` })
  const cancelled = [at(4, 'cancelled'), at(5, 'cancelled')]
  const entry = (rows, resolutions) => pythonEntry(task, latestRuns(rows, day).get(1), day, resolutions)
  for (const status of ['failed', 'timeout', 'uncertain']) {
    const failed = { ...at(2, status), kind:'remote', failure_reason:'原失败' }
    const rows = [at(1, 'failed'), failed, ...cancelled]
    for (const input of [rows, [...rows].reverse()]) {
      const item = entry(input)
      assert.equal(item.issueRunKey, 'remote:2')
      assert.equal(item.time, failed.started_at)
      assert.equal(item.hint, '原失败')
      assert.ok(item.issue)
      const handled = entry(input, new Map([[resolutionKey('task', 'remote:2'), { note:'已核对' }]]))
      assert.equal(handled.label, '已处理')
      assert.ok(!handled.issue)
    }
    assert.equal(entry([...rows, at(3, 'success')]).state, 'cancelled')
    assert.equal(entry([...rows, at(6, 'success')]).state, 'success')
    assert.equal(entry([...rows, at(6, 'running')]).state, 'running')
    assert.equal(entry([...rows, at(6, 'failed')]).issueRunKey, 'local:6')
  }
  assert.equal(entry(cancelled).run.id, 5)
  assert.equal(entry([{ ...at(1,'failed'), started_at:'2026-12-13T15:59:59Z' }, ...cancelled]).state, 'cancelled')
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

test('手动标记已处理按具体失败运行绑定：移出异常、不虚增成功、新失败自动重报警', () => {
  const res = new Map([
    [resolutionKey('task', 'local:10'), { note: '已在本地补跑', resolved_by_name: '管理员', resolved_at: day + 'T09:20:00+08:00', shared: true }],
    [resolutionKey('yingdao_cloud', '7:job-a'), { note: '本地运行成功', resolved_by_name: '管理员', resolved_at: day + 'T09:25:00+08:00', shared: false }],
  ])
  const handledPy = pythonEntry(task, { kind: 'local', id: 10, status: 'failed', time: row.time }, day, res)
  assert.equal(handledPy.issue, false)
  assert.equal(handledPy.success, false)
  assert.equal(handledPy.label, '已处理')
  assert.equal(handledPy.resolved.note, '已在本地补跑')

  // 同一任务当天后续又出现新失败（id=11），旧的已处理标记不会掩盖新失败
  const newerFailedPy = pythonEntry(task, { kind: 'local', id: 11, status: 'failed', time: row.time }, day, res)
  assert.equal(newerFailedPy.issue, true)
  assert.equal(newerFailedPy.resolved, null)
  assert.equal(newerFailedPy.label, '失败')

  // 影刀云多计划：处理 08:30 的 job-a，不影响 18:00 的 job-b
  const cloudA = automationEntry({
    ...row, key: 'yingdao:7a', state: { kind: 'failed', label: '失败' },
    watch: { id: 7, origin: 'cloud', plans: [{ frequency: '每日' }], latest: { job_uuid: 'job-a' } },
  }, day, res)
  const cloudB = automationEntry({
    ...row, key: 'yingdao:7b', state: { kind: 'failed', label: '失败' },
    watch: { id: 7, origin: 'cloud', plans: [{ frequency: '每日' }], latest: { job_uuid: 'job-b' } },
  }, day, res)
  assert.equal(cloudA.issue, false)
  assert.equal(cloudA.label, '已处理')
  assert.equal(cloudB.issue, true)

  const summary = todaySummary([handledPy, cloudA, cloudB], now)
  assert.equal(summary.issues.length, 1)
  assert.equal(summary.completed.length, 0)
  assert.equal(summary.resolved.length, 2)
  assert.equal(summary.finished.length, 2)
  assert.equal(summary.remaining, 0)
})

const failedWatch = (job, origin = 'cloud') => ({
  ...row, state: {kind: 'failed', label: '失败', hint: '原始错误'},
  watch: { id: 7, origin, app_uuid: 'app', plans: [{frequency:'每日'}], latest: {job_uuid: job} },
})
const issueKey = resolutionKey('yingdao_cloud', '7:job-a')
const marked = new Map([[issueKey, { note:'手动处理' }]])

test('同一云运行号换机再次失败时，旧标记和旧重跑不能覆盖新一轮', () => {
  const row = failedWatch('job-a')
  row.watch.latest.started = day + 'T09:57:54+08:00'
  const before = day + 'T08:00:00+08:00'
  const resolved = new Map([[issueKey, { resolved_at: before }]])
  const recoveries = new Map([[issueKey, { state: 'success', created_at: before }]])
  assert.equal(automationEntry(row, day, resolved, recoveries).issue, true)
  resolved.set(issueKey, { resolved_at: day + 'T10:01:00+08:00' })
  assert.equal(automationEntry(row, day, resolved, recoveries).label, '已处理')
})

test('影刀待启动和重跑中均只计进行中，优先于手动标记', () => {
  for (const state of ['pending','running']) {
    const entry = automationEntry(failedWatch('job-a'), day, marked, new Map([[issueKey, {state}]]))
    assert.equal(entry.label,'重跑中')
    assert.equal(entry.state,state)
    assert.equal(entry.resolved,null)
    const summary = todaySummary([entry],now)
    assert.deepEqual(summary.inProgress,[entry])
    assert.equal(summary.issues.length + summary.finished.length + summary.pending.length,0)
  }
})

test('跨时刻本机重跑成功仅恢复指定云计划，其他时刻和新失败继续告警', () => {
  const recovery = {state:'success', ended_at:day+'T10:05:00+08:00'}
  const recoveries = new Map([[issueKey, recovery]])
  const entry = job => automationEntry(failedWatch(job), day, marked, recoveries)
  const first = entry('job-a'), second = entry('job-b')
  assert.equal(first.label,'已重跑成功')
  assert.equal(first.recovered,recovery)
  assert.equal(first.time,recovery.ended_at)
  assert.equal(first.job,'job-a')
  const summary = todaySummary([first,second],now)
  assert.deepEqual(summary.issues,[second])
  assert.deepEqual(summary.completed,[first])
  assert.deepEqual(summary.finished,[first])
  assert.equal(summary.resolved.length,0)
  const newer = entry('job-c')
  assert.deepEqual(todaySummary([newer],now).issues,[newer])
  assert.equal(newer.recovery,null)
  assert.equal(automationEntry(failedWatch('job-a'),'2026-12-15',marked,recoveries).recovery,null)
})

test('重跑失败、停止或状态未知保留异常和日志入口，也可手动处理', () => {
  for (const state of ['failed','stopped','unknown']) {
    const recovery = {state, reason:'本次重跑原因'}
    const attempts = new Map([[issueKey,recovery]])
    const failed = automationEntry(failedWatch('job-a'), day, null, attempts)
    assert.equal(failed.label, state === 'failed' ? '重跑失败' : '失败')
    assert.equal(failed.issue,true)
    assert.equal(failed.recovery,recovery)
    assert.equal(failed.hint,recovery.reason)
    const handled = automationEntry(failedWatch('job-a'), day, marked, attempts)
    assert.equal(handled.issue,false)
    assert.equal(handled.label,'已处理')
    assert.equal(handled.success,false)
    assert.equal(handled.recovery,recovery)
  }
})

test('个人触发器重跑以应用和原运行编号关联，成功记录也可重跑', () => {
  const attempts = new Map([[resolutionKey('yingdao_personal','app:job-a'), {state:'success'}]])
  const item = failedWatch('job-a','personal')
  assert.equal(automationEntry(item,day,null,attempts).success,true)
  assert.equal(automationEntry(failedWatch('job-a'),day,null,attempts).issue,true)
  item.state = {kind:'success',label:'成功'}
  assert.equal(automationEntry(item,day,null,attempts).label,'已重跑成功')
  assert.equal(automationEntry(item,day,null,null).label,'成功')
})

test('调度机重跑成功记录时仅计一次，保留原始结果', () => {
  const source = {...failedWatch('job-a'), state:{kind:'success',label:'成功'}}
  for (const state of ['pending','running','failed','success','stopped']) {
    const retry = {state,runner:'cloud_yingdao',machine:'计划机器'}
    const entry = automationEntry(source,day,null,new Map([[issueKey,retry]]))
    const summary = todaySummary([entry],now)
    assert.equal(entry.rawLabel,'成功')
    assert.equal(entry.issue,state === 'failed')
    assert.equal(summary.completed.length,Number(['success','stopped'].includes(state)))
    assert.equal(summary.inProgress.length,Number(['pending','running'].includes(state)))
    assert.equal(summary.issues.length,Number(state === 'failed'))
  }
})

test('真实错误剥离，等待时列表没有状态文字', () => {
  const fact = '推广下载中心未刷出报表'
  for (const reason of ['【】任务失败，在【主流程】中第11行：出错：' + fact,
    '[2026-12-22 09:00:00] [ERROR] ' + fact,
    '新增0天；待核对 20261221；20261221 推广 重试后失败 ' + fact + '；飞书群告警已发送…']) {
    assert.equal(failureText({ reason, failure_pending: true }), fact)
  }
  assert.equal(failureText({error_message:'Python 退出码 1',failure_pending:true}), '原因待确认，请查看日志')
  const run = {id:9, status:'failed', kind:'remote', failure_reason:fact+'（网页等待超时）'}
  assert.equal(pythonEntry({id:2},run,day).hint, run.failure_reason)
  const row = {time:day+'T05:00:00Z',state:{kind:'failed'},watch:{plans:[],latest:run}}
  assert.equal(automationEntry(row,day).hint,run.failure_reason)
})

import { formatClock, programStatusLabel, shanghaiDateKey, timestampOf, triggerDetail } from './format.js'
import { taskDescription } from '../features/taskCenter/taskDescription.js'

export const unknownFailure = '原因待确认，请查看日志'

export function failureText(run, fallback = '') {
  if (run?.failure_reason) return run.failure_reason
  if (['timeout', 'timed_out'].includes(run?.status)) return '运行超时'
  for (const message of [run?.result_message, run?.error_message, run?.reason, run?.error, run?.stderr, fallback]) {
    for (const raw of String(message || '').slice(-3000).split(/\r?\n/).slice(-16).reverse()) {
      const text = raw.trim().split(/飞书(?:群|群聊)?(?:告警|通知|消息)(?:已发送|发送成功|已发出)|诊断文件|[，,；;]在原空间完成/)[0]
        .replace(/^.*重试(?:\s*\d+\s*次)?后失败[\s:：，,]*/, '')
        .replace(/^[\[【\s]*(?:\d{4}[-/]\d\d[-/]\d\d[ T])?\d\d:\d\d:\d\d(?:[.,]\d+)?(?:Z|[+-]\d\d:\d\d)?[\]】\s|:-]*/, '')
        .replace(/(?:\b(?:cookie|authorization|token|password|secret|api[_-]?key)\s*[:=]|sk-[a-z0-9_-]{12,}).*/i, '')
        .replace(/^新增\s*\d+天[；;]\s*(?:待核对[^；;]*[；;])?/, '')
        .replace(/^(?:【[^】]*】)?任务失败[，,]?\s*(?:在【[^】]*】中第\s*\d+\s*行)?[\s:：]*/, '')
        .replace(/^(?:[\[【]?(?:ERROR|FATAL|错误|异常|出错|运行失败|执行失败|RuntimeError|ValueError|Exception|AssertionError)[\]】]?[\s:：|-]+)+/i, '')
        .replace(/^[\s，,；;。:：|-]+|[\s，,；;。:：|-]+$/g, '')
      if (text && !/^(?:[-—.。…\s]*|(?:Python\s*)?(?:退出码|exit code)\s*[:：=]?\s*-?\d+|(?:任务|运行|执行)?失败|出错|Traceback.*|File ["'].*|[\^~ ]+|(?:开始运行|运行结束|执行结束|日志路径|SPIDERFLY_\w+).*|未配置\s*API|AI\s*不可用|分析中…*)$/i.test(text)) return text.slice(0, 240)
    }
  }
  return unknownFailure
}

export function latestRuns(items, day) {
  const byTask = new Map()
  const cancelled = new Map()
  function keepLatest(target, run, time) {
    const last = target.get(run.task_id)
    const diff = timestampOf(time) - timestampOf(last?.time)
    if (last && (diff < 0 || (diff === 0 && last.id >= run.id))) return
    target.set(run.task_id, { ...run, time })
  }
  for (const run of items) {
    const time = run.started_at || run.created_at
    if (!run.task_id || shanghaiDateKey(time) !== day) continue
    keepLatest(run.status === 'cancelled' ? cancelled : byTask, run, time)
  }
  // 取消重跑不会处理上一次失败。保留原运行的时间、日志和处理标记。
  for (const [id, run] of cancelled) {
    if (!isFailureStatus(byTask.get(id)?.status)) keepLatest(byTask, run, run.time)
  }
  return byTask
}

function scheduled(task, day) {
  if (!task.enabled || task.trigger_type === 'manual') return false
  if (shanghaiDateKey(task.next_run_at) === day) return true
  const date = new Date(day)
  const config = task.trigger_config || {}
  if (task.trigger_type === 'daily') return true
  if (task.trigger_type === 'weekly') return config.weekdays?.map(Number).includes(date.getUTCDay() || 7)
  if (task.trigger_type === 'monthly') return config.day === 'last'
    ? new Date(+date + 86400000).getUTCDate() === 1 : Number(config.day) === date.getUTCDate()
  return false
}

export const isFailureStatus = state => ['failed', 'timeout', 'uncertain'].includes(state)
export const resolutionKey = (source, runKey) => (source && runKey ? source + '|' + runKey : '')
export function pythonEntry(task, run, day, resolutions) {
  const due = scheduled(task, day)
  const next = task.enabled && task.trigger_type !== 'manual' ? task.next_run_at : null
  const rawIssue = isFailureStatus(run?.status)
  const issueSource = 'task'
  const issueRunKey = run ? (run.kind || 'local') + ':' + run.id : ''
  const resolved = rawIssue && issueRunKey ? resolutions?.get(resolutionKey(issueSource, issueRunKey)) || null : null
  const rawLabel = run ? programStatusLabel(run.status) : !task.enabled ? '已停用' : due ? '待运行' : '今日未运行'
  const label = resolved ? '已处理' : rawLabel
  return {
    key: task.id, target: 'tasks', name: task.name, type: 'Python', schedule: triggerDetail(task),
    time: run?.time, end: run?.ended_at, run, state: resolved ? 'resolved' : run?.status, next, due, tables: taskDescription(task.description).tables,
    issue: rawIssue && !resolved, resolved, issueSource, issueRunKey, rawLabel,
    success: run?.status === 'success', label, hint: rawIssue ? failureText(run) : run?.error_message,
  }
}

// Only infer dates from unambiguous rules. A label like “每周” alone has no weekday.
export function watchTime(row, day) {
  const plan = row.watch?.plans[0]
  if (!plan || plan.enabled === false || !/^\d\d:\d\d$/.test(row.clock)) return
  const fields = (plan.rule || '').trim().split(/\s+/)
  const quartz = fields.length >= 6
  const [dom, month, dow, year] = fields.slice(quartz ? 3 : 2)
  if ((month && month !== '*') || (year && year !== '*')) return
  const date = new Date(day)
  if (plan.frequency === '每月') {
    if (Number(dom) !== date.getUTCDate()) return
  } else if (plan.frequency === '每周') {
    const index = date.getUTCDay()
    const weekday = ['SUN','MON','TUE','WED','THU','FRI','SAT'][index]
    if (!dow?.toUpperCase().split(',').some(d => d === weekday || Number(d) === index + Number(quartz)
      || (!quartz && index === 0 && d === '7'))) return
  } else if (plan.frequency !== '每日') return
  return day + 'T' + row.clock + ':00+08:00'
}

export const recoveryActive = recovery => ['pending', 'running'].includes(recovery?.state)
export const recoveryOverridesIssue = recovery => recovery?.state === 'success' || recoveryActive(recovery)

export function automationEntry(row, day, resolutions, recoveries) {
  const next = row.watch ? watchTime(row, day) : row.task?.enabled ? row.task.next_run_at : null
  const time = shanghaiDateKey(row.time) === day ? row.time : null
  const due = shanghaiDateKey(next) === day
  const issueSource = row.watch ? (row.watch.origin === 'personal' ? 'yingdao_personal' : 'yingdao_cloud') : 'codex'
  const issueRunKey = row.watch
    ? (row.watch.latest?.job_uuid ? (row.watch.origin === 'personal' ? row.watch.app_uuid : row.watch.id) + ':' + row.watch.latest.job_uuid : '')
    : (row.task?.latest_run?.id ? row.task.id + ':' + row.task.latest_run.id : '')
  const rawIssue = !!time && isFailureStatus(row.state.kind)
  const originalSuccess = !!time && row.state.kind === 'success'
  const key = (rawIssue || originalSuccess) && resolutionKey(issueSource, issueRunKey)
  // Cloud retries sometimes reuse the job id. Earlier actions only resolve their own attempt.
  const belongs = (item, date) => item && !(issueSource === 'yingdao_cloud' &&
    Date.parse(item[date]) < Date.parse(row.watch.latest?.started || row.watch.latest?.triggered)) ? item : null
  const recovery = key && row.watch ? belongs(recoveries?.get(key), 'created_at') : null
  const recovered = recoveryOverridesIssue(recovery) ? recovery : null
  const failedRetry = recovery?.state === 'failed'
  const issue = rawIssue || failedRetry
  const resolved = issue && key && !recovered ? belongs(resolutions?.get(key), 'resolved_at') : null
  const recoveryTime = recovered?.ended_at || recovered?.started_at || recovered?.created_at
  const rawLabel = time || row.watch?.sync_error || row.task?.sync_error || row.state.kind === 'unknown'
    ? row.state.label : row.disabled ? '已停用' : due ? '待运行' : row.time ? '今日未运行' : row.state.label
  // A retry resolves only this attempt. Leave the source job and its logs untouched.
  const retryLabel = recoveryActive(recovery) ? '重跑中' : recovery?.state === 'success' ? '已重跑成功'
    : recovery?.state === 'failed' ? '重跑失败' : ''
  const label = resolved ? '已处理' : retryLabel || rawLabel
  return {
    key: row.key, target: 'local-automations', name: row.name, type: row.watch ? '影刀' : 'Codex',
    schedule: row.schedule, time: shanghaiDateKey(recoveryTime) === day ? recoveryTime : time,
    next, due, tables: row.tables, label, rawLabel, hint: rawIssue && row.watch
      ? (recovery?.reason ? failureText(recovery) : failureText(row.watch.latest, row.state.hint))
      : recovery?.reason || row.state.hint,
    state: recovered?.state || (resolved ? 'resolved' : failedRetry ? 'failed' : row.state.kind),
    issue: issue && !resolved && !recovered, resolved, recovery, recovered, issueSource, issueRunKey,
    success: recovered ? recovered.state === 'success' : originalSuccess && !failedRetry,
    job: time && row.watch?.latest?.job_uuid,
  }
}

export function todaySummary(entries, now) {
  const day = shanghaiDateKey(now)
  const active = entries.filter(item => item.time || item.due)
  const upcoming = entries.filter(item => timestampOf(item.next) > now && shanghaiDateKey(item.next) === day)
    .sort((a,b) => timestampOf(a.next) - timestampOf(b.next)).slice(0,3)
  const issues = active.filter(item => item.issue)
  const completed = active.filter(item => item.success)
  const resolved = active.filter(item => item.resolved)
  const finished = active.filter(item => item.success || item.resolved)
  const pending = active.filter(item => item.due && !item.time)
  const other = active.filter(item => item.time && !item.issue && !item.success && !item.resolved)
  const inProgress = other.filter(item => ['pending','queued','preparing','running','stopping'].includes(item.state))
  return { active, issues, completed, resolved, finished, pending, upcoming, inProgress, remaining: other.length - inProgress.length }
}

export function taskListTime(task, entry) {
  const clock = entryTime(entry)
  const scheduled = entry.run?.trigger_source === 'schedule' && entry.run?.started_at
  return scheduled && entry.success && task.trigger_config?.time === clock ? '' : clock
}

export function entryTime(entry) {
  return entry.time ? formatClock(entry.time) : ''
}

// 左侧已经显示时间。实际运行时间偏离计划时仍显示原计划。
export function scheduleCaption(item, time) {
  const clock = formatClock(time)
  const schedule = item.schedule || ''
  const period = clock && schedule.endsWith(' ' + clock) ? schedule.slice(0, -clock.length).trim() : schedule
  return !period || period === '—' || period === clock ? item.type : item.type + ' · ' + period
}

// The feed has four rows. Give unused space to the other source.
export function activityGroups(items, pages, recent) {
  const groups = [
    { target: 'tasks', name: 'Python 任务', icon: 'tasks' },
    { target: 'local-automations', name: '影刀看板', icon: 'calendar' },
  ].map(group => ({
    ...group,
    rows: items.filter(item => item.target === group.target)
      .sort((a, b) => timestampOf(a.time) - timestampOf(b.time) || String(a.key).localeCompare(String(b.key))),
  }))
  return groups.map(({ rows, ...group }, i) => {
    const size = 4 - Math.min(2, groups[1 - i].rows.length)
    const total = rows.length
    const count = Math.ceil(total / size)
    const page = Math.min(pages[group.target] ?? (recent ? count : 1), count)
    // For completed tasks, fill the newest page even if the oldest is partial.
    const offset = recent ? total - count * size : 0
    const start = offset + (page - 1) * size
    return { ...group, total, count, page, slots: Math.min(total, size),
      items: rows.slice(Math.max(0, start), start + size) }
  }).filter(group => group.total)
}

import { formatClock, programStatusLabel, shanghaiDateKey, timestampOf, triggerDetail } from './format.js'
import { taskDescription } from '../features/taskCenter/taskDescription.js'

export function latestRuns(items, day) {
  const byTask = new Map()
  for (const run of items) {
    const time = run.started_at || run.created_at
    if (!run.task_id || shanghaiDateKey(time) !== day) continue
    const last = byTask.get(run.task_id)
    const diff = timestampOf(time) - timestampOf(last?.time)
    if (last && (diff < 0 || (diff === 0 && last.id >= run.id))) continue
    byTask.set(run.task_id, { ...run, time })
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

const abnormal = state => ['failed', 'timeout', 'uncertain'].includes(state)
export function pythonEntry(task, run, day) {
  const due = scheduled(task, day)
  const next = task.enabled && task.trigger_type !== 'manual' ? task.next_run_at : null
  const label = run ? programStatusLabel(run.status) : !task.enabled ? '已停用' : due ? '待运行' : '今日未运行'
  return {
    key: task.id, target: 'tasks', name: task.name, type: 'Python', schedule: triggerDetail(task),
    time: run?.time, end: run?.ended_at, run, state: run?.status, next, due, tables: taskDescription(task.description).tables,
    issue: abnormal(run?.status), success: run?.status === 'success', label, hint: run?.error_message,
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

export function automationEntry(row, day) {
  const next = row.watch ? watchTime(row, day) : row.task?.enabled ? row.task.next_run_at : null
  const time = shanghaiDateKey(row.time) === day ? row.time : null
  const due = shanghaiDateKey(next) === day
  const label = time || row.watch?.sync_error || row.task?.sync_error || row.state.kind === 'unknown'
    ? row.state.label : row.disabled ? '已停用' : due ? '待运行' : row.time ? '今日未运行' : row.state.label
  return {
    key: row.key, target: 'local-automations', name: row.name, type: row.watch ? '影刀' : 'Codex',
    schedule: row.schedule, time, next, due, tables: row.tables, label, hint: row.state.hint, state: row.state.kind,
    issue: !!time && abnormal(row.state.kind), success: !!time && row.state.kind === 'success',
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
  const pending = active.filter(item => item.due && !item.time)
  const other = active.filter(item => item.time && !item.issue && !item.success)
  const inProgress = other.filter(item => ['pending','queued','preparing','running','stopping'].includes(item.state))
  return { active, issues, completed, pending, upcoming, inProgress, remaining: other.length - inProgress.length }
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
    { target: 'tasks', name: '任务中心', icon: 'tasks' },
    { target: 'local-automations', name: '我的自动化', icon: 'calendar' },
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

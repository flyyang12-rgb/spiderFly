import { computed, ref, onMounted, onUnmounted } from 'vue'
import { request } from '../../lib/api'
import { useVisibleTimer } from '../../lib/useVisibleTimer.js'

export const base = '/my-automations'
export const post = (path, body = {}) => request(base + path, { method: 'POST', body: JSON.stringify(body) })
export const states = { success: '成功', running: '运行中', failed: '失败', stopped: '已停止', pending: '等待中', unknown: '待确认' }
export const splitTables = value => [...new Set(value.split(/[\n,，;；、]+/).map(x => x.trim()).filter(x => x && x !== '-'))]
export function projectUrl(path) {
  if (!path || !/^[a-zA-Z]:[\\/]/.test(path) || /[:*?"<>|\x00-\x1f\x7f]/.test(path.slice(2))) return ''
  const parts = path.slice(2).split(/[\\/]+/).filter(s => s && s !== '.')
  if (!parts.length || parts.some(part => /[. ]$/.test(part))) return ''
  return 'codex://new?path=' + encodeURIComponent(path)
}
export const runLogs = (id, job, page = 1, cursor = 0, options = {}) =>
  request(base + '/' + id + '/jobs/' + job + '/logs?page=' + page + (cursor ? '&cursor=' + cursor : ''), options)
const triggerLabel = w => w.origin === 'personal' ? '个人触发器' : '云触发器'

const dates = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Shanghai' })
export function runDay(run) {
  const value = run?.started || run?.triggered
  return value && Number.isFinite(Date.parse(value)) ? dates.format(new Date(value)) : ''
}

function logDay(time, day) {
  const value = String(time || '').trim()
  // Cloud timestamps without an offset are Beijing wall times.
  if (/(?:Z|[+-]\d{2}:?\d{2})$/i.test(value)) return runDay({ started: value }) || day
  const us = value.match(/^(\d{1,2})\/(\d{1,2})\/(\d{4})/)
  const iso = value.match(/^(\d{4})[-/](\d{1,2})[-/](\d{1,2})/)
  if (!us && !iso) return day
  const [year, month, date] = us ? [us[3], us[1], us[2]] : iso.slice(1)
  return [year, month.padStart(2, '0'), date.padStart(2, '0')].join('-')
}

// Personal logs arrive oldest first. Each cloud page has the newest line first.
export function dailyLogPage(result, personal, day) {
  const lines = result.logs.filter(line => logDay(line.time, day) === day)
  return {
    logs: personal ? lines : lines.reverse(),
    more: result.more && (personal || logDay(result.logs.at(-1)?.time, day) >= day),
  }
}

function cloudToday(w, day) {
  if (w.origin === 'personal') return w
  const today = item => {
    const lastMachine = plainText(item.latest?.machine || '')
    const base = runDay(item.latest) === day ? item : { ...item, latest: null, failures: 0 }
    return { ...base, lastMachine }
  }
  return { ...today(w), day, plans: w.plans.map(today) }
}

export function timeText(value, full = false, now = new Date()) {
  if (!value || !Number.isFinite(Date.parse(value))) return '—'
  const d = new Date(value)
  const date = dates.format(d)
  const label = full ? date : date === dates.format(now) ? '今天' : date === dates.format(new Date(+now - 86400000))
    ? '昨天' : date.startsWith(dates.format(now).slice(0, 4)) ? date.slice(5) : date
  return label + ' ' + d.toLocaleTimeString('zh-CN', { timeZone: 'Asia/Shanghai', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })
}

export function period(value) {
  if (/工作日|周|星期/.test(value)) return '每周'
  if (/月/.test(value)) return '每月'
  if (/每日|每天|每 1 天|分钟|小时/.test(value)) return '每日'
  return '不定时'
}

// Identifiers stay on records for lookups, not in UI descriptions or copied summaries.
export function plainText(value) {
  return String(value || '')
    .replace(/(?:[\[(（]?\s*(?:(?:应用|任务|运行|执行|app|job|task|run)?\s*(?:uuid|uid|id|编号)\s*[:：=]?\s*)?[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}[\])）]?)/gi, '')
    .trim()
}

function planClock(plan) {
  if (plan.clock != null) return plan.clock
  const fields = (plan.rule || '').trim().split(/\s+/)
  const [minute, hour] = fields.slice(fields.length >= 6 ? 1 : 0)
  if (fields.length >= 5 && fields.length <= 7 && /^[0-9]{1,2}$/.test(hour) && +hour < 24 &&
      /^[0-9]{1,2}$/.test(minute) && +minute < 60) return hour.padStart(2, '0') + ':' + minute.padStart(2, '0')
  return ''
}

function planTime(plan) {
  const fields = (plan.rule || '').trim().split(/\s+/)
  const day = fields[fields.length >= 6 ? 3 : 2]
  const clock = planClock(plan)
  let when = plan.frequency
  if (clock && when === '每月' && /^\d+$/.test(day)) when += ' ' + day + ' 日'
  if (['热键','邮件','文件'].includes(plan.rule)) return plan.rule
  return [when, clock].filter(Boolean).join(' ')
}

export function planLabel(plan) {
  return [...new Set([planTime(plan), plainText(plan.name)].filter(Boolean))].join(' · ')
}

export function watchRows(w, connected) {
  // A cloud watch without any known clock times can only report app-level results.
  if (w.plans.length <= 1 || (w.origin !== 'personal' && !w.plans.some(planClock))) return [watchRow(w, connected)]
  const fallbackMachine = plainText(w.latest?.machine || w.lastMachine || '')
  return w.plans.map((p, i) => {
    const row = watchRow({ ...w, plans: [p], latest: p.latest || null, lastMachine: p.lastMachine || fallbackMachine, failures: p.failures || 0 }, connected)
    if (w.origin !== 'personal' && !w.sync_error && !p.latest && w.latest) {
      row.state = { kind: 'neutral', label: '未匹配', hint: '没有对应此时间的记录，点击查看应用运行记录' }
    }
    row.key += JSON.stringify([p.id || i, p.name, p.rule, row.clock])
    row.multiple = true
    return row
  })
}

export function watchRow(w, connected) {
  const personal = w.origin === 'personal'
  const plan = w.plans[0]
  const clock = plan ? planClock(plan) : ''
  const run = w.latest
  const disabled = personal && w.plans.length > 0 && w.plans.every(p => p.enabled === false)
  const kind = run?.state || 'unknown'
  const state = w.sync_error ? { kind: 'unknown', label: '待同步', hint: w.sync_error }
    : run ? { kind, label: states[kind] || '待确认', hint: plainText(run.reason) }
    : { kind: 'neutral', label: personal ? (disabled ? '已停用' : '等待触发') : !connected ? '未连接' : w.synced_at ? '今日未运行' : '同步中' }
  const machine = personal ? '本机' : plainText(run?.machine || w.lastMachine || '')
  return { key: 'yingdao:' + w.id, source: 'yingdao', triggerLabel: triggerLabel(w), machine, name: plainText(w.name) || '未命名应用', watch: w, state, disabled, tables: w.tables,
    clock, schedule: plan && (clock || plan.frequency === '不定时') ? planTime(plan) : '—',
    time: run?.started || run?.triggered, link: { url: projectUrl(w.project) }, failures: w.failures,
    periods: w.plans.length ? [...new Set(w.plans.map(p => p.frequency))] : w.plan_error ? [] : ['不定时'] }
}

export function isLogError(line) {
  return /error|fatal|失败|异常|错误/i.test((line?.level || '') + ' ' + (line?.text || ''))
}

export function watchDebugDetails(w, run, logs, hint = '') {
  const analysis = run?.state === 'failed'
    ? run.failure_reason || (run === w?.latest ? hint : '') || run.reason
    : ''
  const lines = logs.filter(isLogError)
  const excerpt = (lines.length ? lines : logs).slice(-6).map(l => [l.time, l.level, l.text].filter(Boolean).join(' ')).join('\n')
  return { name: w.name, source: triggerLabel(w), time: run.started || run.triggered,
    machine: run.machine, tables: w.tables, analysis, excerpt, hasErrors: Boolean(lines.length) }
}

export function contextText(w, run, logs) {
  const { excerpt, hasErrors } = watchDebugDetails(w, run, logs)
  const intro = run?.state !== 'failed' && hasErrors
    ? '请结合项目 AGENTS.md 和源码，排查这次影刀运行日志中的错误原因。'
    : '请结合项目 AGENTS.md 和源码，排查这次影刀运行失败的原因。'
  return plainText([intro, '应用：' + w.name, '来源：' + triggerLabel(w),
    '开始时间：' + timeText(run.started, true), run.machine && '执行机器：' + run.machine,
    w.tables.length && '关联数据表：' + w.tables.join('、'), run.reason && '异常备注：' + run.reason,
    excerpt ? '日志摘录：\n' + excerpt.slice(0, 4000) : ''].filter(Boolean).join('\n'))
}

// LAN HTTP does not always expose navigator.clipboard.
export async function copyText(text) {
  try { await navigator.clipboard.writeText(text); return true } catch { /* fallback */ }
  const field = document.createElement('textarea')
  field.value = text
  field.style.cssText = 'position:fixed;top:0;left:-9999px;'
  const container = document.querySelector('dialog[open]') || document.body
  container.appendChild(field)
  field.select()
  try { return document.execCommand('copy') } catch { return false } finally { field.remove() }
}

export function useWatches(expired) {
  const setupMode = ref(''), configuring = ref(false)
  const personalDesktop = computed(() => setupMode.value === 'desktop')
  const desktop = ref([]), cloud = ref([]), personalError = ref(''), readingDesktop = ref(false)
  const day = ref(dates.format(new Date()))
  const watches = computed(() => [...desktop.value, ...cloud.value.map(w => cloudToday(w, day.value))])
  let midnight
  function updateDay() {
    const now = new Date()
    day.value = dates.format(now)
    const tomorrow = Date.parse(day.value + 'T00:00:00+08:00') + 86400000
    midnight = setTimeout(updateDay, tomorrow - now.getTime())
  }
  onMounted(updateDay)
  onUnmounted(() => clearTimeout(midnight))
  const connected = ref(false), error = ref(''), loaded = ref(false)
  const poll = useVisibleTimer(() => load())
  let generation = 0, disposed = false, checkUntil = 0
  function setupDownloaded() {
    if (setupMode.value !== 'first' && !(personalDesktop.value && personalError.value)) return
    configuring.value = true
    checkUntil = Date.now() + 90000
    if (!readingDesktop.value) poll.schedule(2500)
  }
  function returned() {
    if (configuring.value && !document.hidden && !readingDesktop.value) load()
  }
  async function load() {
    const n = ++generation
    poll.stop()
    try {
      const data = await request(base)
      if (disposed || n !== generation) return
      cloud.value = data.watches
      setupMode.value = data.personal_desktop ? 'desktop' : data.personal_available ? 'controller'
        : data.personal_available === false ? 'first' : ''
      connected.value = data.connected
      error.value = ''
      if (data.personal_available) {
        readingDesktop.value = true
        try {
          const items = await request(base + '/personal-apps')
          if (disposed || n !== generation) return
          desktop.value = items.watches
          configuring.value = false
          personalError.value = ''
        } catch (e) {
          if (disposed || n !== generation) return
          if (e.status === 401) expired()
          desktop.value = []
          personalError.value = e.message
        }
      } else {
        desktop.value = []
        personalError.value = ''
      }
    } catch (e) {
      if (disposed || n !== generation) return
      if (e.status === 401) expired()
      desktop.value = []
      if ([401, 403].includes(e.status)) cloud.value = []
      personalError.value = ''
      error.value = e.message
    } finally {
      if (!disposed && n === generation) {
        readingDesktop.value = false
        loaded.value = true
        if (Date.now() >= checkUntil) configuring.value = false
        const syncing = connected.value && cloud.value.some(w => !w.synced_at && !w.sync_error)
        poll.schedule(configuring.value && !personalDesktop.value ? 2500 : syncing ? 3000 : 15000)
      }
    }
  }
  onMounted(() => { window.addEventListener('focus', returned); load() })
  onUnmounted(() => { disposed = true; poll.stop(); window.removeEventListener('focus', returned) })
  return { watches, connected, personalError, personalDesktop, readingDesktop, error, loaded, load,
    setupMode, configuring, setupDownloaded }
}

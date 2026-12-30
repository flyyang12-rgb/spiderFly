import { computed, ref, onMounted, onUnmounted, watch } from 'vue'
import { request } from '../../lib/api'
import { offline } from '../../lib/connection.js'
import { useVisibleTimer } from '../../lib/useVisibleTimer.js'
import { unknownFailure } from '../../lib/today.js'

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
  const value = run?.ended || run?.started || run?.triggered
  return value && Number.isFinite(Date.parse(value)) ? dates.format(new Date(value)) : ''
}

// Presentation only. The controller's busy flag still governs manual actions.
export function maintenanceBadge(label) {
  if (['等待排错', 'T3 排错中', '待核验', '维护中'].includes(label)) return { text: '维护中', tone: 'running' }
  if (label === '维护成功') return { text: label, tone: 'success' }
  if (label === '失败' || label === '维护失败') return { text: '维护失败', tone: 'failed' }
  return null
}

// Never add controller messages to the business failure or its T3 prompt.
export function maintenanceNote(reason, repair) {
  if (!repair) return ''
  const { label } = repair
  const note = plainText(repair.note)
  let action
  if (label === '失败' && note) action = note
  else if (label === '需人工处理') action = note || '请人工处理'
  else if (label === '需核对原对话') action = note || '请核对原 T3 对话，勿重复发送'
  else if (label === '待核对维护状态') action = note || '请核对本次维护结果'
  else if (label === '账号封禁，任务已停用') action = note || label
  else if (label === '待核验' && note.includes('请核对')) action = note
  else return ''

  if (!reason || reason === unknownFailure) return action
  if (action.startsWith(reason + '。')) return action.slice(reason.length + 1)
  if (label === '需人工处理' && action === '请完成验证' &&
      /(?:请|需要?|必须|等待)(?:本人|用户|手动|先)?(?:扫码|扫描二维码|刷脸|完成人脸验证|输入.{0,6}验证码)/.test(reason)) {
    return ''
  }
  if (label === '失败' && action.includes('。')) {
    const first = action.slice(0, action.indexOf('。'))
    if (first && reason.includes(first)) action = action.slice(first.length + 1)
  }
  // A specific login error is clearer than the controller's list of possible blockers.
  if (label === '需人工处理' && action.includes('审批或限流') && /登录|验证码/.test(reason)) {
    if (/请.*登录|请.*验证/.test(reason)) return ''
    action = '请人工处理'
  }
  return reason.includes(action) ? '' : action
}

// A verified retry and the original failure can both be in today's history.
// Put their one shared card below the open log, otherwise below the newest matching run.
export function maintenanceRows(runs, current) {
  const cards = new Map()
  for (const run of runs) {
    const result = run.maintenance
    if (result?.label !== '维护成功' || !result.summary) continue
    const key = result.original || run.job_uuid
    if (!cards.has(key) || run.job_uuid === current) cards.set(key, run)
  }
  const visible = new Set(cards.values())
  return runs.map(run => ({ run, summary: visible.has(run) ? run.maintenance.summary : null }))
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
  if (!personal && result.scoped) return { logs: [...result.logs].reverse(), more: result.more }
  const lines = result.logs.filter(line => logDay(line.time, day) === day)
  return {
    logs: personal ? lines : lines.reverse(),
    more: result.more && (personal || logDay(result.logs.at(-1)?.time, day) >= day),
  }
}

function cloudToday(w, day) {
  if (w.origin === 'personal') return w
  const today = item => runDay(item.latest) === day ? item : { ...item, latest: null, failures: 0 }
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
  return w.plans.map((p, i) => {
    const row = watchRow({ ...w, plans: [p], latest: p.latest || null, failures: p.failures || 0 }, connected)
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
  // Cloud schedule/list only returns enabled plans. An empty list leaves the status unknown.
  const planEnabled = !plan || w.plan_error || (!personal && !connected) ? null
    : personal ? plan.enabled ?? null : plan.enabled !== false
  const kind = run?.state || 'unknown'
  const badge = !personal && run?.state === 'failed' && maintenanceBadge(run.maintenance?.label)
  const state = w.sync_error ? { kind: 'unknown', label: '待同步', hint: w.sync_error }
    : !personal && (run?.maintenance_succeeded || badge?.tone === 'success')
      ? { kind: 'success', label: '维护成功', hint: '查看维护摘要' }
    : badge ? { kind, label: badge.text, maintaining: badge.tone === 'running', hint: plainText(run.reason) }
    : run ? { kind, label: states[kind] || '待确认', hint: plainText(run.reason) }
    : { kind: 'neutral', label: personal ? (disabled ? '已停用' : '等待触发') : !connected ? '未连接' : w.synced_at ? '今日未运行' : '同步中' }
  const machine = personal ? '本机' : [...new Set(w.plans.map(p => plainText(p.machine)).filter(Boolean))].join('、')
  return { key: 'yingdao:' + w.id, source: 'yingdao', triggerLabel: triggerLabel(w), machine, name: plainText(w.name) || '未命名应用', watch: w, state, disabled, tables: w.tables,
    clock, planEnabled, schedule: plan && (clock || plan.frequency === '不定时') ? planTime(plan) : '—',
    time: run?.ended && runDay(run) !== runDay({ started: run.started || run.triggered }) ? run.ended : run?.started || run?.triggered,
    link: { url: projectUrl(w.project) }, failures: w.failures,
    periods: w.plans.length ? [...new Set(w.plans.map(p => p.frequency))] : w.plan_error ? [] : ['不定时'] }
}

export function isLogError(line) {
  if (typeof line?.is_error === 'boolean') return line.is_error
  if (line?.level) return /^(error|fatal|严重错误|错误|失败|异常)$/i.test(line.level.trim())
  return /error|fatal|失败(?!\s*0)|(?<!无)异常|错误/i.test(line?.text || '')
}

export function watchDebugDetails(w, run, logs, hint = '') {
  const analysis = run?.state === 'failed'
    ? run.failure_reason || (run === w?.latest ? hint : '') || run.reason
    : ''
  const lines = logs.filter(isLogError)
  const excerpt = (lines.length ? lines : logs).slice(-6).map(l => [l.time, l.level, l.text].filter(Boolean).join(' ')).join('\n')
  return { name: w.name, analysis, excerpt }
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

export function useWatches(expired, me, day) {
  const setupMode = ref(''), configuring = ref(false)
  const personalDesktop = computed(() => setupMode.value === 'desktop')
  const desktop = ref([]), cloud = ref([]), personalError = ref(''), readingDesktop = ref(false)
  const watches = computed(() => [...desktop.value, ...cloud.value.map(w => cloudToday(w, day.value))])
  watch(offline, value => { if (!value) load() })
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
    if (disposed || !me.value?.id) return
    if (document.hidden || offline.value) { poll.schedule(15000); return }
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
  watch(() => me.value?.id, id => {
    generation++
    poll.stop()
    cloud.value = []
    desktop.value = []
    loaded.value = connected.value = readingDesktop.value = configuring.value = false
    personalError.value = error.value = setupMode.value = ''
    checkUntil = 0
    if (id) load()
  }, { flush: 'sync' })
  onMounted(() => { window.addEventListener('focus', returned); load() })
  onUnmounted(() => { disposed = true; poll.stop(); window.removeEventListener('focus', returned) })
  return { watches, connected, personalError, personalDesktop, readingDesktop, error, loaded, load,
    setupMode, configuring, setupDownloaded }
}

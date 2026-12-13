import { computed, ref, onMounted, onUnmounted } from 'vue'
import { request } from '../../lib/api'
import { useVisibleTimer } from '../../lib/useVisibleTimer.js'
import { actualRunTime, conversationLink, runResult, todayPlan } from './useLocalAutomations'

export const base = '/my-automations'
export const post = (path, body = {}) => request(base + path, { method: 'POST', body: JSON.stringify(body) })
export const states = { success: '成功', running: '运行中', failed: '失败', stopped: '已停止', pending: '等待中', unknown: '待确认' }
export const splitTables = value => [...new Set(value.split(/[\n,，;；、]+/).map(x => x.trim()).filter(x => x && x !== '-'))]
export function projectUrl(path) {
  if (!path || !/^[a-zA-Z]:[\\/]/.test(path) || /[:*?"<>|\x00-\x1f]/.test(path.slice(2))) return ''
  const parts = path.slice(2).split(/[\\/]+/).filter(s => s && s !== '.')
  if (!parts.length || parts.includes('..')) return ''
  return 'codex://new?path=' + encodeURIComponent(path)
}
export const runLogs = (id, job, page = 1, cursor = 0) =>
  request(base + '/' + id + '/jobs/' + job + '/logs?page=' + page + (cursor ? '&cursor=' + cursor : ''))
const triggerLabel = w => w.origin === 'personal' ? '个人触发器' : '云触发器'

export function timeText(value, full = false, now = new Date()) {
  if (!value || !Number.isFinite(Date.parse(value))) return '—'
  const d = new Date(value)
  const dates = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Shanghai' })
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

export function codexRow(task, viewer) {
  const state = task.latest_run ? runResult(task) : todayPlan(task)
  return { key: 'codex:' + task.id, source: 'codex', name: task.name, task, state, tables: [],
    time: actualRunTime(task).datetime, link: conversationLink(task, viewer), periods: [period(task.frequency || '')] }
}

// Identifiers stay on records for lookups, not in UI descriptions or copied summaries.
export function plainText(value) {
  return String(value || '')
    .replace(/(?:[\[(（]?\s*(?:(?:应用|任务|运行|执行|app|job|task|run)?\s*(?:uuid|uid|id|编号)\s*[:：=]?\s*)?[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}[\])）]?)/gi, '')
    .trim()
}

export function planLabel(plan) {
  const fields = (plan.rule || '').trim().split(/\s+/)
  const [minute, hour, day] = fields.slice(fields.length >= 6 ? 1 : 0)
  let when = plan.frequency
  if (fields.length >= 5 && fields.length <= 7 && /^[0-9]{1,2}$/.test(hour) && +hour < 24 &&
      /^[0-9]{1,2}$/.test(minute) && +minute < 60) {
    if (when === '每月' && /^\d+$/.test(day)) when += ' ' + day + ' 日'
    when += ' ' + hour.padStart(2, '0') + ':' + minute.padStart(2, '0')
  } else if (['热键','邮件','文件'].includes(plan.rule)) when = plan.rule
  return [...new Set([when, plainText(plan.name)].filter(Boolean))].join(' · ')
}

export function watchRow(w, connected) {
  const personal = w.origin === 'personal'
  const run = w.latest
  const disabled = personal && w.plans.length > 0 && w.plans.every(p => p.enabled === false)
  const kind = run?.state || 'unknown'
  const state = w.sync_error ? { kind: 'unknown', label: '待同步', hint: w.sync_error }
    : run ? { kind, label: states[kind] || '待确认', hint: plainText(run.reason) }
    : { kind: 'neutral', label: personal ? (disabled ? '已停用' : '等待触发') : !connected ? '未连接' : w.synced_at ? '未运行' : '同步中' }
  return { key: 'yingdao:' + w.id, source: 'yingdao', triggerLabel: triggerLabel(w), name: plainText(w.name) || '未命名应用', watch: w, state, disabled, tables: w.tables,
    time: run?.started, link: { url: projectUrl(w.project) }, failures: w.failures,
    periods: w.plans.length ? [...new Set(w.plans.map(p => p.frequency))] : w.plan_error ? [] : ['不定时'] }
}

export function contextText(w, run, logs) {
  const lines = logs.filter(l => /error|fatal|失败|异常|错误/i.test(l.level + ' ' + l.text))
  const excerpt = (lines.length ? lines : logs).slice(0, 6).map(l => [l.time, l.level, l.text].filter(Boolean).join(' ')).join('\n')
  return plainText(['请结合项目 AGENTS.md 和源码，排查这次影刀运行失败的原因。', '应用：' + w.name, '来源：' + triggerLabel(w),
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
  const container = document.querySelector('.automation-drawer[open]') || document.body
  container.appendChild(field)
  field.select()
  try { return document.execCommand('copy') } catch { return false } finally { field.remove() }
}

export function useWatches(expired) {
  const desktop = ref([]), cloud = ref([]), personalError = ref(''), readingDesktop = ref(false)
  const watches = computed(() => [...desktop.value, ...cloud.value])
  const connected = ref(false), error = ref(''), loaded = ref(false)
  const poll = useVisibleTimer(() => load())
  let generation = 0, disposed = false
  async function load() {
    const n = ++generation
    poll.stop()
    try {
      const data = await request(base)
      if (disposed || n !== generation) return
      cloud.value = data.watches
      connected.value = data.connected
      error.value = ''
      if (data.personal_available) {
        readingDesktop.value = true
        try {
          const items = await request(base + '/personal-apps')
          if (disposed || n !== generation) return
          desktop.value = items.watches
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
        poll.schedule(connected.value && cloud.value.some(w => !w.synced_at && !w.sync_error) ? 3000 : 15000)
      }
    }
  }
  onMounted(load)
  onUnmounted(() => { disposed = true; poll.stop() })
  return { watches, connected, personalError, readingDesktop, error, loaded, load }
}

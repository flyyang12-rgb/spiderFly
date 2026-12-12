import { onMounted, onUnmounted, ref } from 'vue'
import { useVisibleTimer } from '../../lib/useVisibleTimer.js'
import { request } from '../../lib/api'

export const taskKey = task => JSON.stringify([task.source_id, task.id])

export function rejudgeState(task, busyKey = null) {
  const judging = task.evaluation?.judging || busyKey === taskKey(task)
  return { disabled: Boolean(busyKey) || judging || !task.can_rejudge,
    label: judging ? '判断中…' : '重新判断', hint: task.rejudge_hint || '重新读取最新结果并判断' }
}

export function actualRunTime(task) {
  const run = task.latest_run
  const entries = run
    ? [['运行时间', run.started_at], ['完成时间', run.finished_at]]
    : [['运行时间', task.last_run_at]]
  for (const [label, value] of entries) {
    if (!value) continue
    const date = new Date(value)
    if (Number.isNaN(date.valueOf())) continue
    return { label, value: date.toLocaleString('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }), datetime: date.toISOString() }
  }
  return { label: '运行时间', value: run || task.last_run_at ? '时间未提供' : '尚未运行', datetime: null }
}

export function runResult(task) {
  if (task.sync_error) return { kind: 'unknown', label: '待同步', hint: '暂时无法读取最新运行结果' }
  if (!task.latest_run) return { kind: 'pending', label: '未开始', hint: '尚无运行记录，等待原软件执行' }
  if (task.evaluation) return { ...task.evaluation, label: { success: '成功', failed: '失败' }[task.evaluation.kind] || '待确认' }
  const state = task.latest_run.state
  const labels = { running: '运行中', pending: '等待执行', stopped: '已停止', failed: '失败' }
  return { kind: state.kind, label: labels[state.kind] || '待确认', hint: state.label || '尚未取得完整结果' }
}

export function todayPlan(task, now = new Date()) {
  if (task.sync_error) return { kind: 'unknown', label: '待同步', hint: '暂时无法读取最新状态' }
  const sameDay = value => value && new Date(value).toLocaleDateString() === now.toLocaleDateString()
  const next = task.next_run_at && new Date(task.next_run_at)
  if (task.latest_run?.state?.kind === 'running') return { kind: 'running', label: sameDay(task.latest_run.started_at) ? '今日运行中' : '运行中' }
  if (sameDay(task.latest_run?.finished_at || task.latest_run?.started_at || task.latest_run?.delivered_at)) {
    if (task.evaluation) return { ...task.evaluation, label: '今日' + task.evaluation.label }
    const state = task.latest_run.state
    const label = { running: '运行中', success: '已完成', failed: '失败', stopped: '已停止', pending: '等待执行' }[state.kind] || '待确认'
    return { kind: state.kind, label: '今日' + label, hint: state.raw === 'delivered' ? '已投递，执行结果未确认' : state.label }
  }
  if (task.raw_status === 'ended' || task.raw_status === 'inactive') return { kind: 'finished', label: '已结束' }
  if (task.enabled === null) return { kind: 'unknown', label: '待确认' }
  if (!task.enabled) return { kind: 'stopped', label: '已暂停' }
  if (sameDay(task.next_run_at)) return next > now
    ? { kind: 'pending', label: '今日未开始', hint: '等待原软件触发下一次计划' }
    : { kind: 'review', label: '今日待确认', hint: '计划时间已到，尚无运行记录' }
  if (next && next > now) return !task.latest_run && !task.last_run_at
    ? { kind: 'pending', label: '未开始' }
    : { kind: 'neutral', label: '暂无今日记录' }
  return { kind: 'unknown', label: '待确认', hint: '原软件未提供下一次计划时间' }
}

export function conversationLink(task, viewer) {
  if (task.source_id === 'codex' && task.origin === 'account') {
    const ref = task.latest_run?.conversation || task.conversation
    if (ref?.type === 'chatgpt' && /^[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i.test(ref.id))
      return { url: `https://chatgpt.com/c/${ref.id}`, external: true }
    return { url: null, label: '暂无对话', hint: '原软件尚未提供可打开的对话' }
  }
  if (viewer?.can_open_local_apps !== true) return { url: null, label: '仅限来源电脑', hint: '请在运行 SpiderFly 的电脑打开原对话' }
  const session = task.latest_run?.session_id
  if (!session) return { url: null, label: '暂无对话', hint: '原软件尚未提供本任务的运行会话' }
  if (typeof session !== 'string' || !/^[a-zA-Z0-9_-]{1,128}$/.test(session)) return { url: null, label: '暂不可跳转', hint: '原软件未提供可识别的会话编号' }
  if (task.source_id === 'codex' && task.family === 'codex') return { url: `codex://threads/${session}` }
  if (task.source_id === 'qoder-cn' && task.family === 'qoder') return { url: `qoder-cn://chat/open?sessionId=${encodeURIComponent(session)}` }
  return { url: null, label: '暂不可跳转', hint: '请在原软件中查看此任务' }
}

export function useLocalAutomations(onSessionExpired) {
  const snapshot = ref(null), error = ref(''), refreshing = ref(false)
  const notificationBusy = ref(false), notificationError = ref('')
  const rejudgeBusy = ref(null), rejudgeError = ref(null)
  let disposed = false, generation = 0, controller, rejudgeController
  const poll = useVisibleTimer(() => refresh())
  function scheduleRefresh() {
    poll.schedule(snapshot.value?.tasks.some(task => task.evaluation?.judging) ? 2000 : 15000)
  }
  async function refresh(force = false) {
    poll.stop()
    const current = ++generation
    controller?.abort()
    controller = new AbortController()
    refreshing.value = true
    try {
      const value = await request('/local-automations' + (force ? '?refresh=true' : ''), { signal: controller.signal })
      if (disposed || current !== generation) return
      snapshot.value = value
      error.value = ''
    } catch (failure) {
      if (disposed || current !== generation || failure.name === 'AbortError') return
      if (failure.status === 401) onSessionExpired?.()
      if ([401, 403, 409].includes(failure.status)) snapshot.value = null
      error.value = failure.message
    } finally {
      if (!disposed && current === generation) { refreshing.value = false; scheduleRefresh() }
    }
  }
  async function rejudge(task) {
    if (rejudgeState(task, rejudgeBusy.value).disabled) return
    const key = taskKey(task)
    rejudgeBusy.value = key
    rejudgeError.value = null
    poll.stop()
    generation++
    controller?.abort()
    refreshing.value = false
    rejudgeController = new AbortController()
    try {
      const value = await request(`/local-automations/${encodeURIComponent(task.source_id)}/tasks/${encodeURIComponent(task.id)}/rejudge`,
        { method: 'POST', body: '{}', signal: rejudgeController.signal })
      if (disposed) return
      if (snapshot.value) snapshot.value = { ...snapshot.value, tasks: snapshot.value.tasks.map(item =>
        taskKey(item) === key && item.latest_run?.id === value.run_id ? { ...item, evaluation: value.evaluation } : item) }
      await refresh(true)
    } catch (failure) {
      if (disposed || failure.name === 'AbortError') return
      if (failure.status === 401) onSessionExpired?.()
      rejudgeError.value = { key, message: failure.message }
      if (failure.status === 409) await refresh(true)
    } finally {
      if (!disposed) { rejudgeBusy.value = null; scheduleRefresh() }
    }
  }
  async function saveNotifications(enabled) {
    if (notificationBusy.value) return
    notificationBusy.value = true
    notificationError.value = ''
    try {
      const value = await request('/local-automations/monitor', { method: 'POST', body: JSON.stringify({ notifications_enabled: enabled }) })
      if (disposed) return
      if (snapshot.value) snapshot.value = { ...snapshot.value, monitor: value }
      await refresh()
    } catch (failure) {
      if (disposed) return
      if (failure.status === 401) onSessionExpired?.()
      notificationError.value = failure.message
    } finally { if (!disposed) notificationBusy.value = false }
  }
  onMounted(() => refresh(true))
  onUnmounted(() => { disposed = true; generation++; controller?.abort(); rejudgeController?.abort() })
  return { snapshot, error, refreshing, refresh, notificationBusy, notificationError, saveNotifications, rejudgeBusy, rejudgeError, rejudge }
}

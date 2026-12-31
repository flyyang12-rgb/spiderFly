import { onBeforeUnmount, onMounted, ref } from 'vue'
import { request } from '../../lib/api'
import { useVisibleTimer } from '../../lib/useVisibleTimer.js'

export function agentVersion(version) {
  return /^2\.0\.\d+$/.test(version) ? '2.0' : version
}

export const hostStateLabels = {
  upgrading: '升级中',
  pending: '待批准', non_dispatch: '暂停接单', idle: '调度空闲', running: '运行中',
  stopping: '正在停止', offline: '离线', uncertain: '状态待确认', rejected: '已拒绝', revoked: '已撤销',
}

export const runStatusLabels = {
  queued: '排队中', preparing: '准备环境', running: '运行中', stopping: '正在停止',
  uncertain: '状态待确认', succeeded: '成功', failed: '失败', cancelled: '已取消', timed_out: '超时',
}

export const activeRunStates = new Set(['queued', 'preparing', 'running', 'stopping', 'uncertain'])

export function useHosts({ onSessionExpired, drawerOnly = false }) {
  const hosts = ref([])
  const viewer = ref(null)
  const loading = ref(!drawerOnly)
  const refreshing = ref(false)
  const loadError = ref('')
  const actionError = ref('')
  const notice = ref('')
  const busy = ref('')
  const enrollment = ref(null)
  const upgradeRequests = new Map()
  const selectedRunId = ref(null)
  const runDetail = ref(null)
  const detailLoading = ref(false)
  const detailError = ref('')
  let disposed = false
  const poll = useVisibleTimer(() => refresh(true))
  let refreshSequence = 0
  let detailController

  function fail(error, target) {
    if (disposed) return
    target.value = error.message || '连接失败，请稍后重试'
    if (error.status === 401) onSessionExpired()
  }

  async function loadRunDetail(id, quiet = false) {
    if (disposed || id == null || selectedRunId.value !== id) return
    if (drawerOnly) poll.stop()
    detailController?.abort()
    detailController = new AbortController()
    const { signal } = detailController
    if (!quiet) {
      detailLoading.value = true
      detailError.value = ''
    }
    try {
      const result = await request(`/remote-runs/${id}`, { signal })
      if (signal.aborted) return
      runDetail.value = result
      detailError.value = ''
      if (drawerOnly) {
        if (activeRunStates.has(result.status)) poll.schedule(2500)
        else if (result.failure_pending || ['pending', 'generating'].includes(result.maintenance?.status)) poll.schedule(5000)
      }
    } catch (error) {
      if (!signal.aborted) fail(error, detailError)
    } finally {
      if (!signal.aborted) {
        detailLoading.value = false
        detailController = null
      }
    }
  }

  async function openRun(id) {
    selectedRunId.value = id
    runDetail.value = null
    await loadRunDetail(id)
  }

  function closeRun() {
    if (drawerOnly) poll.stop()
    detailController?.abort()
    selectedRunId.value = null
    runDetail.value = null
    detailError.value = ''
    detailLoading.value = false
  }

  function scheduleRefresh() {
    if (disposed) return
    const active = hosts.value.some(host => host.active_run_id) || activeRunStates.has(runDetail.value?.status)
    poll.schedule(active ? 2500 : 5000)
  }

  async function loadActiveTaskName(host) {
    try {
      const run = runDetail.value?.id === host.active_run_id
        ? runDetail.value
        : await request(`/remote-runs/${host.active_run_id}`)
      host.active_task_name = run.task_name
    } catch (error) {
      if (!disposed && error.status === 401) onSessionExpired()
      // Keep the run link usable and retry the name on the next refresh.
    }
  }

  async function refresh(quiet = false) {
    if (drawerOnly) return loadRunDetail(selectedRunId.value, quiet)
    poll.stop()
    const sequence = ++refreshSequence
    if (!quiet) refreshing.value = true
    try {
      const hostResult = await request('/hosts?with_viewer=true')
      if (disposed || sequence !== refreshSequence) return
      // Reuse names only while the same run is still active on a computer.
      const names = new Map(hosts.value.filter(host => host.active_run_id).map(host => [host.active_run_id, host.active_task_name]))
      // Older controllers return the original array and cannot identify the viewer.
      const rows = Array.isArray(hostResult) ? hostResult : hostResult.hosts
      hosts.value = rows.map(host => ({ ...host, active_task_name: host.active_task_name || names.get(host.active_run_id) }))
      viewer.value = hostResult.viewer || null
      loadError.value = ''
      loading.value = false
      if (selectedRunId.value != null) await loadRunDetail(selectedRunId.value, true)
      if (disposed || sequence !== refreshSequence) return
      const unnamed = hosts.value.filter(host => host.active_run_id && !host.active_task_name)
      await Promise.all(unnamed.map(loadActiveTaskName))
    } catch (error) {
      if (sequence === refreshSequence) {
        viewer.value = null
        fail(error, loadError)
      }
    } finally {
      if (sequence === refreshSequence) {
        loading.value = false
        refreshing.value = false
        scheduleRefresh()
      }
    }
  }

  async function perform(key, operation, successMessage) {
    if (busy.value) return null
    busy.value = key
    actionError.value = ''
    notice.value = ''
    try {
      const result = await operation()
      if (disposed) return result
      notice.value = typeof successMessage === 'function' ? successMessage(result) : successMessage
      await refresh(true)
      return result
    } catch (error) {
      fail(error, actionError)
      return null
    } finally {
      busy.value = ''
    }
  }

  async function createEnrollment() {
    const result = await perform('enrollment', () => request('/hosts/enrollment-codes', { method: 'POST', body: '{}' }), '接入码已生成，请在有效期内用于一台新电脑。')
    if (result && !disposed) enrollment.value = result
  }

  async function hostAction(host, action) {
    const verbs = { approve: '批准', reject: '拒绝', revoke: '撤销' }
    return perform(`host:${host.id}`, () => request(`/hosts/${host.id}/${action}`, { method: 'POST', body: '{}' }), `已${verbs[action]}宿主机「${host.name}」`)
  }

  async function deleteHost(host) {
    const result = await perform(`delete:${host.id}`, () => request(`/hosts/${host.id}`, { method: 'DELETE', body: '{}' }), `已永久删除「${host.name}」`)
    if (result) hosts.value = hosts.value.filter(item => item.id !== host.id)
    return result
  }

  async function upgradeHost(host) {
    if (['succeeded', 'failed', 'expired', 'cancelled'].includes(host.agent_update?.status)) upgradeRequests.delete(host.id)
    if (!upgradeRequests.has(host.id)) {
      const bytes = crypto.getRandomValues(new Uint8Array(16))
      upgradeRequests.set(host.id, Array.from(bytes, byte => byte.toString(16).padStart(2, '0')).join(''))
    }
    const result = await perform(`upgrade:${host.id}`, () => request(`/hosts/${host.id}/upgrade`, {
      method: 'POST', body: JSON.stringify({ request_id: upgradeRequests.get(host.id) }),
    }), '升级请求已提交。')
    if (result) upgradeRequests.delete(host.id)
    return result
  }

  async function setMode(host) {
    const enabled = !host.dispatch_enabled
    return perform(`host:${host.id}`, () => request(`/hosts/${host.id}/mode`, {
      method: 'PATCH', body: JSON.stringify({ dispatch_enabled: enabled, revision: host.dispatch_revision }),
    }), `已${enabled ? '开启' : '关闭'}「${host.name}」的调度。`)
  }

  async function stopRun(run) {
    return perform(`stop:${run.id}`, () => request(`/remote-runs/${run.id}/stop`, { method: 'POST', body: '{}' }),
      (result) => result.status === 'cancelled' ? `运行 #${run.id} 已取消。` : `已请求停止运行 #${run.id}，等待宿主机确认。`)
  }

  async function activateCandidate(maintenance) {
    return perform(`candidate:${maintenance.update_id}`, () => request(`/task-versions/updates/${maintenance.update_id}/activate`, {
      method: 'POST', body: '{}',
    }), (result) => `已确认使用 v${result.version}，远程重跑 #${result.remote_run_id} 已提交到原宿主机。`)
  }

  async function dismissCandidate(maintenance) {
    return perform(`candidate:${maintenance.update_id}`, () => request(`/task-versions/updates/${maintenance.update_id}/stop`, {
      method: 'POST', body: '{}',
    }), '已保留候选历史，本次不启用也不重跑。')
  }

  onMounted(() => { if (!drawerOnly) refresh() })
  onBeforeUnmount(() => {
    disposed = true
    refreshSequence += 1
    detailController?.abort()
    enrollment.value = null
  })

  return {
    hosts, viewer, loading, refreshing, loadError, actionError, notice, busy, enrollment,
    selectedRunId, runDetail, detailLoading, detailError,
    refresh, createEnrollment, hostAction, deleteHost, upgradeHost, setMode, stopRun,
    activateCandidate, dismissCandidate,
    openRun, closeRun, loadRunDetail,
  }
}

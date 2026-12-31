<script setup>
import FailureAdvice from '../executions/FailureAdvice.vue'
import { failureText } from '../../lib/today.js'
import { offline } from '../../lib/connection.js'
import WorkspaceIcon from '../../components/WorkspaceIcon.vue'
import UiSelect from '../../components/UiSelect.vue'
import { computed, nextTick, ref, watch } from 'vue'
import { formatFileSize, formatTime, compactTime } from '../../lib/format'
import { useWorkspaceContext } from '../../workspace/context'
import { activeRunStates, agentVersion, hostStateLabels, runStatusLabels, useHosts } from './useHosts'
import EnvironmentDetails from './EnvironmentDetails.vue'
import RunLog from './RunLog.vue'
import { remoteLogBlocks, missingReason } from '../executions/runLog.js'
import UiDialog from '../../components/UiDialog.vue'
import AgentFinder from './AgentFinder.vue'

const { handleSessionExpired, isSuperAdmin } = useWorkspaceContext()
const props = defineProps({ openRunId: { type: Number, default: null }, drawerOnly: Boolean })
const emit = defineEmits(['run-opened', 'close'])
const {
  hosts, viewer, loading, refreshing, loadError, actionError, notice, busy, enrollment,
  selectedRunId, runDetail, detailLoading, detailError,
  refresh, createEnrollment, hostAction, deleteHost, upgradeHost, setMode, stopRun,
  activateCandidate, dismissCandidate,
  openRun, closeRun, loadRunDetail,
} = useHosts({ onSessionExpired: handleSessionExpired, drawerOnly: props.drawerOnly })

const confirmation = ref(null)
const deletingHost = ref(null)

async function confirmDeleteHost() {
  if (!deletingHost.value || busy.value) return
  const host = deletingHost.value
  if (await deleteHost(host)) {
    if (selectedHostId.value === host.id) selectedHostId.value = null
    deletingHost.value = null
  }
}
const codeInput = ref(null)
const runDrawer = ref(null)
const hostDrawer = ref(null)
const connectOpen = ref(false)
const finderOpen = ref(false)
const selectedHostId = ref(null)
const selectedHost = computed(() => hosts.value.find(host => host.id === selectedHostId.value) || null)
const hostFilter = ref('current')
const statusFilter = ref('all')
const hostQuery = ref('')
const statusOptions = [
  { value: 'all', label: '全部' }, { value: 'idle', label: '空闲' },
  { value: 'running', label: '运行中' }, { value: 'offline', label: '离线' },
]
const scopedHosts = computed(() => {
  const query = hostQuery.value.trim().toLowerCase()
  return hosts.value.filter(host => {
    const inScope = hostFilter.value === 'all' || (hostFilter.value === 'current'
      ? ['pending', 'approved'].includes(host.approval_status) : host.approval_status === hostFilter.value)
    return inScope && (!query || host.name.toLowerCase().includes(query))
  })
})
function matchesStatus(host, status) {
  return status === 'all' || host.state === status || (status === 'running' && host.state === 'stopping')
}
const statusCounts = computed(() => Object.fromEntries(statusOptions.map(({ value }) =>
  [value, scopedHosts.value.filter(host => matchesStatus(host, value)).length])))
const visibleHosts = computed(() => scopedHosts.value.filter(host => matchesStatus(host, statusFilter.value)))
const currentHost = computed(() => viewer.value?.kind === 'agent' ? hosts.value.find(host => host.id === viewer.value.host_id) : null)

function tone(state) {
  if (['idle', 'succeeded'].includes(state)) return 'good'
  if (['failed', 'timed_out', 'revoked', 'rejected'].includes(state)) return 'danger'
  if (['pending', 'uncertain', 'stopping'].includes(state)) return 'warning'
  if (['running', 'preparing', 'queued'].includes(state)) return 'info'
  return 'neutral'
}

const egoLabels = {
  ready: '可调用', missing: '未找到', stopped: '未启动', unreachable: '连接失败',
  offline: '—', outdated: '需升级 Agent', disabled: '未检测', busy: '待空闲', pending: '待检测'
}
function egoState(host) {
  if (offline.value || !host.online || host.approval_status !== 'approved') return 'offline'
  if (host.supports_ego_probe === false) return 'outdated'
  if (!host.interactive_session || !host.dispatch_enabled || !host.agent_dispatch_enabled || host.upgrade_pending) return 'disabled'
  return host.ego_status || (host.active_run_id ? 'busy' : 'pending')
}

function hostLabel(host) {
  if (host.state === 'idle') return '空闲'
  if (host.state === 'non_dispatch' && !host.dispatch_enabled) return '调度关闭'
  return hostStateLabels[host.state] || host.state
}

function hostHint(host) {
  if (host.state !== 'offline' && host.online === false) return '离线'
  if (host.state !== 'non_dispatch') return ''
  if (!host.dispatch_enabled) return ''
  if (!host.agent_dispatch_enabled) return '旧版 Agent 已暂停接单'
  if (!host.interactive_session) return '桌面会话不可用'
  return ''
}

function upgradeReason(host) {
  if (!host.remote_upgrade_supported) return '首次需在目标电脑更新到 0.5.0'
  if (!host.online) return '目标电脑离线'
  if (host.upgrade_pending) return '正在升级或等待结果确认'
  if (host.active_run_id) return '任务结束后可升级'
  return `升级至 Agent ${host.current_agent_version}`
}

function upgradeLabel(job) {
  return { queued: '等待升级', downloading: '正在下载', installing: '正在升级',
    awaiting_reconnect: '等待重连', succeeded: `已升级至 ${job.target_version}`,
    failed: '升级失败', uncertain: '升级结果待确认', expired: '升级请求已过期', cancelled: '升级已取消' }[job.status] || job.status
}

function openHostDrawer(id) {
  confirmation.value = null
  selectedHostId.value = id
}

function closeHostDrawer() {
  confirmation.value = null
  selectedHostId.value = null
}

watch(selectedHost, (host) => {
  if (!host && selectedHostId.value != null) {
    confirmation.value = null
    selectedHostId.value = null
  }
})

watch(selectedHostId, async (id, previous, onCleanup) => {
  if (id == null) return
  const trigger = document.activeElement
  const previousOverflow = document.body.style.overflow
  document.body.style.overflow = 'hidden'
  const onKey = (event) => {
    if (event.key !== 'Escape' || deletingHost.value || selectedRunId.value != null) return
    event.preventDefault()
    event.stopPropagation()
    if (confirmation.value) confirmation.value = null
    else closeHostDrawer()
  }
  document.addEventListener('keydown', onKey, true)
  onCleanup(() => {
    document.removeEventListener('keydown', onKey, true)
    if (selectedRunId.value == null) document.body.style.overflow = previousOverflow
    if (trigger?.isConnected) trigger.focus({ preventScroll: true })
  })
  await nextTick()
  if (selectedHostId.value === id) hostDrawer.value?.focus({ preventScroll: true })
})

function artifactUrl(value) {
  try {
    const url = new URL(value, window.location.origin)
    return url.origin === window.location.origin && url.pathname.startsWith('/api/') ? url.href : null
  } catch { return null }
}

const runLogs = computed(() => {
  const events = runDetail.value?.events || []
  const start = events.findIndex(event => event.kind === 'started')
  return {
    preparation: start > 0 ? remoteLogBlocks(events.slice(0, start)) : [],
    execution: remoteLogBlocks(start < 0 ? events : events.slice(start)),
  }
})
const runMessage = computed(() => {
  const detail = runDetail.value
  if (detail?.status === 'succeeded' && detail.error?.trim() === '执行成功') return ''
  return missingReason(detail?.error, runLogs.value.execution)
})

function showRun(id) {
  openRun(id)
}

watch([() => props.openRunId, loading], ([id, isLoading]) => {
  if (!id || isLoading) return
  showRun(id)
  if (!props.drawerOnly) emit('run-opened')
}, { immediate: true })

function closeDetails() {
  closeRun()
}

function afterDrawerLeave() {
  if (props.drawerOnly && selectedRunId.value == null) emit('close')
}

watch(selectedRunId, async (id, previous, onCleanup) => {
  if (id == null) return
  const trigger = document.activeElement
  const app = document.getElementById('app')
  const previousInert = app?.inert
  const previousOverflow = document.body.style.overflow
  if (app) app.inert = true
  document.body.style.overflow = 'hidden'
  document.addEventListener('keydown', drawerKeyboard, true)
  onCleanup(() => {
    document.removeEventListener('keydown', drawerKeyboard, true)
    if (app) app.inert = previousInert
    document.body.style.overflow = previousOverflow
    if (trigger?.isConnected) trigger.focus({ preventScroll: true })
  })
  await nextTick()
  if (selectedRunId.value === id) runDrawer.value?.focus({ preventScroll: true })
}, { immediate: true })

function drawerKeyboard(event) {
  if (event.key === 'Escape') {
    event.preventDefault()
    event.stopPropagation()
    closeDetails()
  }
  if (event.key !== 'Tab' || !runDrawer.value) return
  const controls = [...runDrawer.value.querySelectorAll('button:not(:disabled), a[href], input:not(:disabled), select:not(:disabled), textarea:not(:disabled), summary, [tabindex="0"]')]
    .filter(element => element.getClientRects().length && getComputedStyle(element).visibility !== 'hidden')
  const first = controls[0]
  const last = controls.at(-1)
  if (!first) {
    event.preventDefault()
    runDrawer.value.focus({ preventScroll: true })
  } else if (event.shiftKey && (document.activeElement === first || document.activeElement === runDrawer.value || !runDrawer.value.contains(document.activeElement))) {
    event.preventDefault()
    last.focus()
  } else if (!event.shiftKey && (document.activeElement === last || !runDrawer.value.contains(document.activeElement))) {
    event.preventDefault()
    first.focus()
  }
}

async function confirmAction() {
  if (!confirmation.value) return
  const { host, action } = confirmation.value
  const result = await hostAction(host, action)
  if (result) confirmation.value = null
}

async function copyCode() {
  if (!enrollment.value) return
  try {
    if (!navigator.clipboard) throw new Error('clipboard unavailable')
    await navigator.clipboard.writeText(enrollment.value.code)
    notice.value = '接入码已复制。'
  } catch {
    codeInput.value?.focus()
    codeInput.value?.select()
    notice.value = '接入码已选中，请按 Ctrl+C 复制。'
  }
}
</script>

<template>
  <section v-if="!drawerOnly" class="hosts-page" aria-label="宿主机管理">
    <p v-if="notice" class="host-feedback success" role="status">{{ notice }}</p>
    <p v-if="actionError" class="host-feedback error" role="alert">{{ actionError }}</p>
    <div v-if="loadError" class="host-feedback error" role="alert">
      <span>刷新失败，当前显示上次结果。{{ loadError }}</span>
      <button class="host-button" type="button" :disabled="offline || refreshing" @click="refresh()">重新载入</button>
    </div>
    <div v-if="loading" class="host-empty" role="status">正在加载…</div>

    <template v-else>
      <section class="host-panel host-computers" aria-labelledby="host-list-heading">
        <h2 id="host-list-heading" class="sr-only">宿主机列表</h2>
        <Teleport to="#center-tools">
          <div class="center-actions host-toolbar">
            <button class="center-icon" type="button" aria-label="刷新" title="刷新宿主机" :disabled="offline || refreshing" @click="refresh()"><WorkspaceIcon name="refresh" /></button>
            <button class="button secondary compact" type="button" aria-haspopup="dialog" @click="finderOpen = true">查找接入程序</button>
            <button class="button compact" :class="connectOpen ? 'secondary' : 'primary'" type="button" :aria-expanded="connectOpen" aria-controls="host-enrollment-panel" @click="connectOpen = !connectOpen">
              <WorkspaceIcon v-if="!connectOpen" name="add" />{{ connectOpen ? '收起接入' : '接入新电脑' }}
            </button>
          </div>
        </Teleport>
        <div class="machine-tools">
          <div class="host-status-bar" role="group" aria-label="宿主机状态">
            <button v-for="option in statusOptions" :key="option.value" type="button" :aria-pressed="statusFilter === option.value" @click="statusFilter = option.value">
              {{ option.label }} <span>{{ statusCounts[option.value] }}</span>
            </button>
          </div>
          <div class="machine-search">
            <UiSelect id="host-filter" v-model="hostFilter" label="接入范围" :options="[{value:'current',label:'当前接入'},{value:'pending',label:'待批准'},{value:'approved',label:'已批准'},{value:'all',label:'全部登记'}]" />
            <label class="center-query">
              <WorkspaceIcon name="search" /><input v-model="hostQuery" type="search" aria-label="搜索电脑名称" placeholder="搜索电脑名称" />
            </label>
          </div>
        </div>
        <div class="host-summary">
          <span v-if="viewer?.kind === 'controller'" class="controller-label"><WorkspaceIcon name="desktop" />当前电脑 · 主控部署机</span>
          <span v-else-if="currentHost && !visibleHosts.includes(currentHost)">当前电脑 · {{ currentHost.name }}（不在当前筛选内）</span>
          <span v-else-if="viewer?.kind === 'shared'">多台电脑共用连接地址，无法识别当前电脑</span>
          <span v-else-if="viewer?.kind === 'unknown'" title="请确认这台电脑的 Agent 在线，且浏览器直连同一主控。">未识别到当前电脑</span>
        </div>

        <section v-show="connectOpen" id="host-enrollment-panel" class="host-connect" aria-label="接入新电脑">
          <div class="host-card-actions">
            <button class="host-button primary" type="button" :disabled="offline || Boolean(busy)" @click="createEnrollment">{{ busy === 'enrollment' ? '正在生成…' : '生成接入码' }}</button>
            <a class="host-button" href="/api/hosts/agent-download" download>下载 Agent 安装包</a>
          </div>
          <details class="host-guide">
            <summary>接入步骤</summary>
            <ol class="host-steps">
              <li>在目标电脑登录 Windows 桌面，解压 Agent 并打开“安装并接入Agent”，填写接入信息。</li>
              <li>点击电脑卡片打开详情，核对机器标识并批准接入。</li>
              <li>两端开启调度后，在任务中选择这台电脑。</li>
            </ol>
          </details>
          <div v-if="enrollment" class="host-enrollment" aria-live="polite">
            <label for="host-enrollment-code">接入码</label>
            <div class="host-copy-row"><input id="host-enrollment-code" ref="codeInput" :value="enrollment.code" readonly autocomplete="off" spellcheck="false" @focus="$event.target.select()" /><button class="host-button" type="button" @click="copyCode">复制</button></div>
            <p>{{ formatTime(enrollment.expires_at) }} 到期 · 仅限一台电脑 · 离开本页后无法再次查看</p>
            <label for="host-server-url">主控地址</label>
            <input id="host-server-url" :value="enrollment.server_url" readonly @focus="$event.target.select()" />
            <p>若为 127.0.0.1 或 localhost，请改用主控的局域网 IP。</p>
            <button class="host-button quiet" type="button" @click="enrollment = null">隐藏接入码</button>
          </div>
        </section>

        <div v-if="!visibleHosts.length" class="host-empty" role="status"><strong>{{ hosts.length ? '没有符合条件的电脑' : '暂无已登记电脑' }}</strong></div>
        <div v-else class="host-list">
          <article v-for="host in visibleHosts" :key="host.id" class="host-card" :class="{ selected: selectedHostId === host.id }" @click="openHostDrawer(host.id)">
            <div class="machine-heading">
              <div class="host-name-line"><WorkspaceIcon name="desktop" /><h3>{{ host.name }}</h3><span v-if="host.id === currentHost?.id" class="host-viewer">当前电脑</span></div>
              <span class="host-badge" :class="tone(host.state)"><i aria-hidden="true"></i>{{ hostLabel(host) }}</span>
            </div>
            <dl class="machine-stats">
              <div><dt>当前任务</dt><dd><button v-if="host.active_run_id" class="host-task-link" type="button" @click.stop="showRun(host.active_run_id)">{{ host.active_task_name || '运行 #' + host.active_run_id }}</button><template v-else>—</template></dd></div>
              <div><dt>Ego 浏览器</dt><dd><span class="ego-state" :class="egoState(host)">{{ egoLabels[egoState(host)] }}</span></dd></div>
            </dl>
            <div class="machine-footer">
              <span v-if="hostHint(host)" class="host-card-hint warning">{{ hostHint(host) }}</span>
              <span v-else class="host-card-version">Agent {{ agentVersion(host.agent_version) || '未知' }}<em v-if="isSuperAdmin && host.agent_update_available" class="upgrade-tag">可升级</em></span>
              <button class="host-button quiet host-details-toggle" type="button" aria-haspopup="dialog" :aria-label="`${host.name}：查看详情`" @click.stop="openHostDrawer(host.id)">详情</button>
            </div>
          </article>
        </div>
      </section>
    </template>
    <AgentFinder v-if="finderOpen" @close="finderOpen = false" />
    <Teleport to="body">
      <Transition name="run-drawer">
        <div v-if="selectedHost" class="hosts-page management-workspace host-drawer-layer host-info-layer" @mousedown.self="closeHostDrawer">
          <section ref="hostDrawer" class="host-drawer host-info-drawer" role="dialog" aria-modal="true" aria-labelledby="host-detail-heading" tabindex="-1">
            <header class="host-info-header">
              <h2 id="host-detail-heading">电脑详情</h2>
              <button class="run-drawer-close" type="button" aria-label="关闭电脑详情" @click="closeHostDrawer">×</button>
            </header>
            <div class="host-info-body">
              <div class="host-info-title-row">
                <div class="host-name-line">
                  <WorkspaceIcon name="desktop" />
                  <h3>{{ selectedHost.name }}</h3>
                  <span v-if="selectedHost.id === currentHost?.id" class="host-viewer">当前电脑</span>
                </div>
                <span class="host-badge" :class="tone(selectedHost.state)"><i aria-hidden="true"></i>{{ hostLabel(selectedHost) }}</span>
                <span class="source-pill">Agent {{ agentVersion(selectedHost.agent_version) || '未知' }}</span>
              </div>
              <dl class="host-meta-card">
                <dt>计算机名</dt>
                <dd class="computer-name">{{ selectedHost.computer_name || '—' }}</dd>
                <dt>当前任务</dt>
                <dd><button v-if="selectedHost.active_run_id" class="host-task-link" type="button" @click="showRun(selectedHost.active_run_id)">{{ selectedHost.active_task_name || '运行 #' + selectedHost.active_run_id }}</button><template v-else>—</template></dd>
                <dt>Ego 浏览器</dt>
                <dd><span class="ego-state" :class="egoState(selectedHost)">{{ egoLabels[egoState(selectedHost)] }}</span></dd>
                <dt>调度</dt>
                <dd>
                  <span :class="{ 'dispatch-on': selectedHost.dispatch_enabled }">{{ selectedHost.dispatch_enabled ? '已开启' : '已关闭' }}</span>
                  <span v-if="!selectedHost.shared_dispatch && selectedHost.online && selectedHost.dispatch_enabled && !selectedHost.agent_dispatch_enabled" class="host-session-alert">（旧版 Agent 需在托盘开启）</span>
                </dd>
                <template v-if="!selectedHost.interactive_session">
                  <dt>桌面会话</dt>
                  <dd class="host-session-alert">不可用</dd>
                </template>
                <dt>最近心跳</dt>
                <dd :title="formatTime(selectedHost.last_seen_at)">{{ selectedHost.last_seen_at ? compactTime(selectedHost.last_seen_at) : '—' }}</dd>
              </dl>
              <details :key="selectedHost.id" class="host-identity" :open="selectedHost.approval_status === 'pending'">
                <summary>高级信息</summary>
                <dl>
                  <dt>Agent 版本</dt><dd>{{ selectedHost.agent_version || '—' }}</dd>
                  <dt>电脑编号</dt><dd>#{{ selectedHost.id }}</dd>
                  <dt>设备标识</dt><dd><code>{{ selectedHost.machine_id }}</code></dd>
                </dl>
              </details>
              <p v-if="selectedHost.environment_reporting_supported === false" class="host-help">Agent 0.4.0 起可回传业务环境和依赖版本。</p>
              <p v-if="selectedHost.approval_status === 'approved' && selectedHost.agent_update_available && selectedHost.remote_upgrade_supported === false" class="host-help">远程升级需要 Agent 0.5.0 或以上。</p>
              <div v-if="selectedHost.agent_update && selectedHost.agent_update.status !== 'succeeded'" class="host-update-status" aria-live="polite">
                <details v-if="['failed', 'uncertain'].includes(selectedHost.agent_update.status)"><summary>{{ upgradeLabel(selectedHost.agent_update) }}</summary><p>{{ selectedHost.agent_update.message }}</p></details>
                <span v-else>{{ upgradeLabel(selectedHost.agent_update) }}</span>
              </div>
              <p v-if="selectedHost.active_run_id && selectedHost.approval_status === 'approved'" class="host-help">任务结束后可更改调度模式。</p>
              <div v-if="confirmation?.host.id === selectedHost.id" class="host-confirm" @keydown.esc.stop="confirmation = null">
                <p>{{ confirmation.action === 'revoke' ? `撤销「${selectedHost.name}」后，它将无法继续连接主控。` : `拒绝「${selectedHost.name}」的接入申请？` }}</p>
                <div class="host-card-actions"><button class="host-button" type="button" :disabled="Boolean(busy)" @click="confirmation = null">取消</button><button class="host-button danger" type="button" :disabled="offline || Boolean(busy)" @click="confirmAction">{{ busy ? '处理中…' : confirmation.action === 'revoke' ? '确认撤销' : '确认拒绝' }}</button></div>
              </div>
            </div>
            <footer class="host-info-footer">
              <template v-if="selectedHost.approval_status === 'pending'">
                <button class="host-button danger-ghost" type="button" :disabled="offline || Boolean(busy)" @click="confirmation = { host: selectedHost, action: 'reject' }">拒绝</button>
                <button class="host-button primary" type="button" :disabled="offline || Boolean(busy)" @click="hostAction(selectedHost, 'approve')">{{ busy === `host:${selectedHost.id}` ? '处理中…' : '批准接入' }}</button>
              </template>
              <template v-else-if="selectedHost.approval_status === 'approved'">
                <button class="host-button danger-ghost" type="button" :disabled="offline || Boolean(busy)" @click="confirmation = { host: selectedHost, action: 'revoke' }">撤销接入</button>
                <div class="host-card-actions">
                  <button v-if="isSuperAdmin && selectedHost.agent_update_available" class="host-button host-upgrade" type="button" :title="upgradeReason(selectedHost)" :aria-label="`${selectedHost.name}：${upgradeReason(selectedHost)}`" :disabled="offline || (Boolean(busy) || !selectedHost.remote_upgrade_supported || !selectedHost.online || Boolean(selectedHost.active_run_id) || selectedHost.upgrade_pending)" @click="upgradeHost(selectedHost)">
                    <svg viewBox="0 0 20 20" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M10 14V3m-5 5 5-5 5 5M4 17h12" /></svg>
                    {{ busy === `upgrade:${selectedHost.id}` ? '提交中…' : '升级' }}
                  </button>
                  <button class="host-button" type="button" :disabled="offline || (Boolean(busy) || Boolean(selectedHost.active_run_id))" @click="setMode(selectedHost)">{{ busy === `host:${selectedHost.id}` ? '处理中…' : selectedHost.dispatch_enabled ? '关闭调度' : '开启调度' }}</button>
                </div>
              </template>
              <template v-else-if="selectedHost.approval_status === 'revoked'">
                <button class="host-button danger" type="button" :disabled="offline || Boolean(busy)" @click="actionError = ''; deletingHost = selectedHost">永久删除</button>
              </template>
            </footer>
          </section>
        </div>
      </Transition>
    </Teleport>
    <UiDialog v-if="deletingHost" title="永久删除电脑" :close-disabled="Boolean(busy)" @close="deletingHost = null">
      <p>删除「{{ deletingHost.name }}」的登记和接入凭据。运行记录将不再显示这台电脑和它的记录。再次使用需重新接入。</p>
      <p v-if="actionError" class="danger-text" role="alert">{{ actionError }}</p>
      <template #footer><button class="button secondary" type="button" :disabled="Boolean(busy)" @click="deletingHost = null">取消</button><button class="button danger" type="button" :disabled="offline || Boolean(busy)" @click="confirmDeleteHost">{{ busy ? '删除中…' : '确认永久删除' }}</button></template>
    </UiDialog>
  </section>
  <Teleport to="body">
      <Transition name="run-drawer" :appear="drawerOnly" @after-leave="afterDrawerLeave">
        <div v-if="selectedRunId != null" class="hosts-page management-workspace host-drawer-layer" @mousedown.self="closeDetails">
          <section id="remote-run-detail" ref="runDrawer" class="host-drawer" role="dialog" aria-modal="true" aria-labelledby="run-detail-heading" tabindex="-1">
            <header class="run-drawer-heading">
              <div class="run-drawer-title"><h2 id="run-detail-heading">{{ runDetail?.task_name || '日志与结果' }}</h2><span>运行 #{{ selectedRunId }}<template v-if="runDetail?.version_sequence != null"> · v{{ runDetail.version_sequence }}</template></span></div>
              <div class="host-card-actions">
                <button class="host-button" type="button" :disabled="offline || detailLoading" @click="loadRunDetail(selectedRunId)">{{ detailLoading ? '刷新中…' : '刷新' }}</button>
                <button class="run-drawer-close" type="button" aria-label="关闭日志与结果" @click="closeDetails">×</button>
              </div>
            </header>
            <div class="run-drawer-body">
              <p v-if="actionError" class="host-feedback error" role="alert">{{ actionError }}</p>
              <p v-if="notice" class="host-feedback success" role="status">{{ notice }}</p>
              <p v-if="detailLoading" class="host-help" role="status">正在加载…</p>
              <div v-if="detailError" class="host-feedback error" role="alert"><span>日志读取失败。{{ detailError }}</span><button class="host-button" type="button" @click="loadRunDetail(selectedRunId)" :disabled="offline">重试</button></div>
              <div v-if="runDetail" class="run-detail-layout">
                <aside class="run-context" aria-label="执行详情">
                  <div class="host-detail-summary"><div><h3>执行详情</h3><p>{{ runDetail.host_name }} · <span class="host-badge" :class="tone(runDetail.status)"><i aria-hidden="true"></i>{{ runStatusLabels[runDetail.status] || runDetail.status }}</span></p></div><button v-if="activeRunStates.has(runDetail.status) && !runDetail.stop_requested" class="host-button danger" type="button" :disabled="offline || Boolean(busy)" @click="stopRun(runDetail)">{{ busy === `stop:${runDetail.id}` ? '正在请求…' : runDetail.status === 'queued' ? '取消排队' : '请求停止' }}</button></div>
                  <p v-if="runDetail.stop_requested && activeRunStates.has(runDetail.status)" class="host-inline-warning">正在停止，等待电脑确认。</p>
                  <p v-if="runDetail.status === 'uncertain'" class="host-inline-warning">运行状态待确认，暂不接收新任务。</p>
                  <p v-if="runDetail.waiting_reason" class="host-help">{{ runDetail.waiting_reason }}</p>
                  <FailureAdvice v-if="['failed', 'timed_out'].includes(runDetail.status)" :reason="failureText(runDetail, runMessage)" :pending="runDetail.failure_pending" />
                  <p v-else-if="runMessage" class="host-feedback" :class="runDetail.status === 'succeeded' ? 'success' : ['failed', 'timed_out'].includes(runDetail.status) ? 'error' : ''">{{ runMessage }}</p>
                  <div v-if="runDetail.collection_progress" class="host-progress">
                    <strong>采集进度</strong>
                    <p>{{ runDetail.collection_progress.latest.stage || '任务上报' }}<template v-if="runDetail.collection_progress.latest.page != null"> · 第 {{ runDetail.collection_progress.latest.page }} 页</template><template v-if="runDetail.collection_progress.latest.collected != null"> · 已采集 {{ runDetail.collection_progress.latest.collected }} 条</template><template v-if="runDetail.collection_progress.latest.total != null"> / {{ runDetail.collection_progress.latest.total }} 条</template></p>
                    <small>{{ runDetail.collection_progress.latest.message || `已收到 ${runDetail.collection_progress.event_count} 条结构化进度` }}</small>
                  </div>
                  <div v-if="runDetail.maintenance" class="host-maintenance" :class="{ ready: runDetail.maintenance.status === 'candidate' }">
                    <div><strong>AI 维护建议</strong><p v-if="['pending','generating'].includes(runDetail.maintenance.status)">正在生成修复建议，完成后由管理员确认。</p><p v-else-if="runDetail.maintenance.status === 'candidate'">v{{ runDetail.maintenance.sequence }} 尚未试运行。确认后启用，并在原电脑重新运行。</p><p v-else-if="runDetail.maintenance.status === 'activated'">已启用，重跑记录 #{{ runDetail.maintenance.rerun_remote_run_id }}。</p><p v-else>{{ runDetail.maintenance.note || '暂无修复建议。' }}</p></div>
                    <div v-if="runDetail.maintenance.status === 'candidate'" class="host-maintenance-actions"><a class="host-button" :href="`/api/task-versions/versions/${runDetail.maintenance.candidate_version_id}/download`" download>下载候选源码</a><button class="host-button" type="button" :disabled="offline || Boolean(busy)" @click="dismissCandidate(runDetail.maintenance)">暂不使用</button><button class="host-button primary" type="button" :disabled="offline || Boolean(busy)" @click="activateCandidate(runDetail.maintenance)">{{ busy === `candidate:${runDetail.maintenance.update_id}` ? '正在确认…' : '确认并重新运行' }}</button></div>
                  </div>
                  <dl class="host-run-facts"><div><dt>提交时间</dt><dd>{{ formatTime(runDetail.created_at) }}</dd></div><div><dt>开始时间</dt><dd>{{ formatTime(runDetail.started_at) }}</dd></div><div><dt>结束时间</dt><dd>{{ formatTime(runDetail.finished_at) }}</dd></div><div><dt>退出码</dt><dd>{{ runDetail.exit_code ?? '—' }}</dd></div></dl>
                  <details class="host-technical"><summary>版本信息</summary><p v-if="runDetail.project_entry">项目入口 {{ runDetail.project_entry }} · 项目版本 {{ runDetail.project_digest.slice(0, 12) }}</p><p v-else>代码版本 v{{ runDetail.version_sequence ?? '—' }}</p><code>{{ runDetail.package_hash }}</code></details>
                  <EnvironmentDetails :environment="runDetail.environment" :status="runDetail.environment_status" />
                </aside>
                <section class="run-output" aria-label="日志与结果">
                  <h3>运行日志</h3>
                  <p v-if="runDetail.events_truncated" class="host-help">显示最近 500 条，完整日志保存在主控。</p>
                  <RunLog :blocks="runLogs.execution" />
                  <details v-if="runLogs.preparation.length" class="run-preparation">
                    <summary>环境准备</summary>
                    <RunLog :blocks="runLogs.preparation" />
                  </details>
                  <h4 v-if="runDetail.artifacts?.length" class="host-subheading">结果文件</h4>
                  <ul v-if="runDetail.artifacts?.length" class="host-artifacts"><li v-for="artifact in runDetail.artifacts" :key="artifact.name"><div><strong>{{ artifact.name }}</strong><span>{{ formatFileSize(artifact.size) }}</span></div><a v-if="artifactUrl(artifact.download_url)" class="host-button" :href="artifactUrl(artifact.download_url)" :aria-label="`下载 ${artifact.name}`" download>下载</a><span v-else class="host-help">下载地址不可用</span></li></ul>
                </section>
              </div>
            </div>
          </section>
        </div>
      </Transition>
  </Teleport>
</template>

<style scoped>
.hosts-page { --host-green: #009139; --host-ink: var(--ink); --host-text: #292b28; --host-muted: var(--muted); --host-border: #dfe3df; --host-soft: #f7f8f6; display: grid; width: min(var(--content-width), 100%); min-width: 0; margin: 0 auto; gap: 16px; color: var(--host-text); font-size: var(--workspace-body); line-height: 1.55; }
.hosts-page *, .hosts-page *::before, .hosts-page *::after { box-sizing: border-box; }
.hosts-page h2, .hosts-page h3, .hosts-page h4, .hosts-page p, .hosts-page dl { margin: 0; }
.hosts-page h2 { color: var(--host-ink); font-size: 20px; line-height: 28px; }
.hosts-page h3 { color: var(--host-ink); font-size: var(--ui-heading); line-height: 22px; }
.hosts-page h4 { color: var(--host-ink); font-size: var(--ui-heading); line-height: 20px; }
.hosts-page code { font-family: 'SFMono-Regular', Consolas, monospace; overflow-wrap: anywhere; }
.host-detail-summary { display: flex; align-items: center; justify-content: space-between; gap: 12px; min-width: 0; }
.host-button { display: inline-flex; flex: 0 0 auto; align-items: center; justify-content: center; gap: 7px; min-height: 42px; padding: 8px 13px; border: 1px solid; border-radius: 8px; font-family: inherit; font-size: var(--workspace-body); font-weight: 500; line-height: 20px; text-decoration: none; white-space: nowrap; cursor: pointer; transition: background-color 140ms, border-color 140ms, transform 140ms; }
.host-button:active:not(:disabled) { transform: translateY(1px); }
.host-button.primary { font-weight: 650; }
.host-button.quiet { border-color: transparent; background: transparent; color: var(--action-green); }
.host-button[aria-expanded="true"] { border-color: #9ebba7; background: #e6f1e9; color: #195d39; }
.host-button:disabled, .hosts-page input:disabled, .hosts-page select:disabled { opacity: .55; cursor: not-allowed; }
.hosts-page :is(button, a, input, select, summary, [tabindex]):focus-visible { outline: 2px solid var(--control-focus); outline-offset: 2px; }
.host-feedback { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px; padding: 12px 16px; border: 1px solid var(--host-border); border-radius: 8px; overflow-wrap: anywhere; }
.host-feedback.success { background: #edf8f0; border-color: #bddfc9; color: #176b35; }
.host-feedback.error { background: #fff4f0; border-color: #efd0c6; color: #a53721; }
.host-panel { min-width: 0; }
.host-toolbar .button.secondary { background: white; border-color: var(--border); }
.host-toolbar .button[aria-expanded="true"] { background: var(--brand-soft); color: var(--brand-strong); }
.host-toolbar .button.primary { background: var(--brand); border-color: var(--brand); }
.controller-label { display: inline-flex; align-items: center; gap: 6px; }
.controller-label .workspace-icon { width: 16px; height: 16px; }
.host-summary { display: flex; align-items: center; flex-wrap: wrap; gap: 8px 20px; padding-bottom: 16px; color: var(--host-muted); font-size: var(--workspace-caption); }
.host-connect { display: grid; gap: 12px; margin-bottom: 16px; padding: 16px; border: 1px solid var(--border); border-radius: 12px; background: white; }
.host-connect .host-guide { margin-top: 0; }
.host-guide { margin-top: 16px; color: var(--host-muted); font-size: var(--workspace-caption); }
.host-guide summary { width: fit-content; cursor: pointer; }
.host-steps { display: grid; gap: 8px; margin: 12px 0 0; padding-left: 20px; }
.host-help { color: var(--host-muted); font-size: var(--workspace-caption); line-height: 20px; overflow-wrap: anywhere; }
.host-panel > .host-help { margin-bottom: 12px; }
.host-maintenance { display: flex; align-items: center; justify-content: space-between; gap: 16px; margin: 12px 0; padding: 14px 16px; border: 1px solid #ead8b5; border-radius: 10px; background: #fffaf0; }
.host-maintenance.ready { border-color: #b9ddc6; background: #f5fbf6; }
.host-maintenance p { margin-top: 3px; color: var(--host-muted); font-size: var(--workspace-caption); }
.host-progress { display: grid; gap: 3px; margin: 12px 0; padding: 14px 16px; border: 1px solid #cfe1d5; border-radius: 10px; background: #f6faf7; }
.host-progress p { color: var(--host-text); }
.host-progress small { color: var(--host-muted); }
.host-maintenance-actions { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 8px; }
.host-enrollment { display: grid; gap: 8px; margin-top: 16px; padding: 16px; border: 1px solid #bddfc9; border-radius: 8px; background: #f5fbf6; }
.host-enrollment p { color: var(--host-muted); font-size: var(--workspace-caption); }
.host-enrollment > .host-button { justify-self: start; }
.host-copy-row { display: flex; gap: 8px; }
.host-copy-row input { font-family: Consolas, monospace; }
.hosts-page label { font-size: var(--workspace-body); font-weight: 600; }
.hosts-page input, .hosts-page select { width: 100%; min-width: 0; height: var(--field-height); padding: 0 11px; border: 1px solid var(--host-border); border-radius: 8px; background: #fff; color: var(--host-text); font-family: inherit; font-size: var(--workspace-body); line-height: 20px; }
.hosts-page select { border-color: var(--control-line); color: var(--control-ink); cursor: pointer; }
.hosts-page input:hover, .hosts-page select:hover { border-color: #b8c2b8; }
.hosts-page input:focus, .hosts-page select:focus { border-color: var(--host-green); }
.host-inline-warning { padding: 10px 12px; border: 1px solid #e7dca8; border-radius: 8px; background: #fffbeb; color: #715912; font-size: var(--workspace-caption); overflow-wrap: anywhere; }
.host-status-bar { display: flex; gap: 4px; flex-wrap: wrap; }
.host-status-bar button { display: flex; gap: 5px; align-items: center; padding: 6px 14px; border: 0; border-radius: 8px; background: transparent; color: var(--host-muted); font-size: 14px; cursor: pointer; white-space: nowrap; }
.host-status-bar button:hover { background: #edf0ed; color: var(--ink); }
.host-status-bar button[aria-pressed="true"] { background: #e3f3e8; color: var(--brand-strong); font-weight: 600; }
.host-status-bar button span { font-variant-numeric: tabular-nums; }
.machine-tools, .machine-search, .machine-heading, .machine-footer { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
.machine-tools { --workspace-body: 14px; --field-height: 38px; flex-wrap: wrap; margin-bottom: 20px; }
.machine-search { gap: 10px; max-width: 100%; }
.machine-search .ui-select { width: 116px; flex: none; }
.host-summary:empty { display: none; }
.host-list { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 310px), 1fr)); align-items: stretch; gap: 18px; }
.host-card { display: flex; flex-direction: column; min-width: 0; border: 1px solid var(--border); border-radius: 13px; padding: 18px 20px 10px; background: white; cursor: pointer; transition: border-color 140ms ease, box-shadow 140ms ease; }
.host-card:hover { border-color: #a6d4b7; }
.host-card.selected { border-color: var(--brand); box-shadow: 0 0 0 2px rgba(0, 145, 57, 0.14); }
.host-name-line .workspace-icon { width: 20px; height: 20px; color: #517862; flex: none; }
.machine-heading { align-items: flex-start; }
.machine-heading h3 { overflow-wrap: anywhere; }
.host-card .machine-stats { display: grid; gap: 10px; margin: 18px 0 16px; }
.machine-stats > div { display: grid; grid-template-columns: 84px minmax(0, 1fr); align-items: baseline; gap: 8px; }
.machine-stats dt, .machine-stats dd { font-size: 14px; margin: 0; }
.machine-stats dt { color: var(--host-muted); }
.machine-stats dd { overflow-wrap: anywhere; }
.machine-footer { margin-top: auto; border-top: 1px solid #eef2ef; padding-top: 8px; }
.machine-footer .host-button { margin-left: auto; min-height: 30px; font-size: 13.5px; padding: 2px 4px; }
.host-details-toggle::after { content: ''; width: 6px; height: 6px; border: solid currentColor; border-width: 0 1.5px 1.5px 0; transform: rotate(-45deg); }
.host-card-version { display: inline-flex; align-items: center; gap: 6px; color: var(--host-muted); font-size: var(--workspace-caption); font-variant-numeric: tabular-nums; }
.upgrade-tag { font-style: normal; padding: 1px 6px; border-radius: 999px; background: #fcf6db; color: #775e16; font-size: 11px; font-weight: 600; }
.host-card-hint.warning { color: #975509; font-weight: 500; }
.host-task-link { max-width: 100%; padding: 0; border: 0; background: transparent; color: var(--ink); font: inherit; text-align: left; overflow-wrap: anywhere; cursor: pointer; }
.host-task-link:hover { color: var(--brand-strong); text-decoration: underline; }
.host-name-line { display: flex; align-items: center; flex-wrap: wrap; gap: 4px 8px; }
.host-viewer { display: inline-flex; align-items: center; padding: 1px 7px; border: 1px solid #c4d8dc; border-radius: 6px; background: #eff6f7; color: #365c66; font-size: var(--workspace-caption); font-weight: 550; line-height: 18px; white-space: nowrap; }
.host-card-hint:empty { display: none; }
.host-badge { display: inline-flex; flex: 0 0 auto; align-items: center; gap: 5px; padding: 2px 8px; border-radius: 6px; background: #edf0ed; color: #535f56; font-size: var(--workspace-caption); font-weight: 550; line-height: 18px; white-space: nowrap; }
.host-badge i { width: 6px; height: 6px; flex: 0 0 auto; border-radius: 50%; background: currentColor; }
.host-badge.good { background: #eaf6ed; color: #167536; }
.host-badge.danger { background: #fff0ea; color: #a53721; }
.host-badge.warning { background: #fcf6db; color: #775e16; }
.host-badge.info { background: #eaf2f4; color: #365f6b; }
.machine-heading .host-badge { background: none; padding-inline: 0; color: var(--muted); font-size: 14px; font-weight: 500; }
.machine-heading .host-badge i { width: 7px; height: 7px; opacity: .85; }
.machine-heading .host-badge.good { color: var(--state-success); }
.machine-heading .host-badge.info { color: var(--state-running); }
.machine-heading .host-badge.danger { color: var(--state-failed); }
.machine-heading .host-badge.warning { color: var(--state-warning); }
.host-card-hint { color: var(--host-muted); font-size: var(--workspace-caption); overflow-wrap: anywhere; }
.host-facts, .host-run-facts { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; }
.host-facts div, .host-run-facts div { min-width: 0; }
.host-facts dt, .host-run-facts dt { color: var(--host-muted); font-size: var(--workspace-caption); }
.host-facts dd, .host-run-facts dd { margin: 4px 0 0; font-size: var(--workspace-body); overflow-wrap: anywhere; }
.ego-state { color: var(--host-muted); }
.ego-state.ready { color: #167536; }
.ego-state:is(.unreachable, .stopped) { color: #975509; }
.ego-state:is(.ready, .unreachable, .stopped)::before { content: ''; display: inline-block; width: 6px; height: 6px; margin: 0 6px 2px 0; border-radius: 50%; background: currentColor; }
.host-card-actions { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; }
.host-machine-info > .host-help { margin-top: 8px; }
.host-update-status { margin-top: 8px; font-size: var(--workspace-caption); color: var(--host-muted); overflow-wrap: anywhere; }
.host-update-status summary { width: fit-content; cursor: pointer; color: #a53721; }
.host-update-status details p { margin-top: 8px; }
.host-confirm { display: grid; gap: 12px; margin-top: 12px; padding: 12px; border: 1px solid #efd0c6; border-radius: 8px; background: #fff8f5; }
.host-confirm .host-card-actions { justify-content: flex-end; }
.host-empty { display: grid; gap: 4px; padding: 28px 16px; border-radius: 8px; background: var(--host-soft); text-align: center; }
.host-empty strong { font-size: var(--ui-heading); font-weight: 600; }
.host-empty p { color: var(--host-muted); font-size: var(--workspace-caption); }
.host-artifacts { list-style: none; margin: 0; padding: 0; }
.host-detail-summary { margin-bottom: 16px; align-items: flex-start; }
.host-detail-summary strong { font-size: var(--ui-heading); overflow-wrap: anywhere; }
.host-detail-summary p { margin-top: 4px; color: var(--host-muted); }
.run-context > .host-inline-warning, .run-context > .host-feedback { margin-bottom: 12px; }
.host-technical { margin-top: 16px; padding-top: 12px; border-top: 1px solid #ecefec; }
.host-technical summary { cursor: pointer; font-size: var(--workspace-caption); }
.host-technical p { margin: 8px 0; color: var(--host-muted); font-size: var(--workspace-caption); }
.host-technical code { font-size: var(--workspace-caption); }
.host-machine-info { margin-top: 16px; padding-top: 16px; border-top: 1px solid #ecefec; }
.host-machine-meta { display: flex; justify-content: space-between; align-items: flex-end; flex-wrap: wrap; gap: 12px; margin-top: 16px; }
.host-machine-meta p { margin-top: 4px; color: var(--host-muted); font-size: var(--workspace-caption); overflow-wrap: anywhere; }
.host-subheading { margin: 20px 0 8px !important; }
.host-artifacts li { display: flex; justify-content: space-between; align-items: center; gap: 12px; padding: 12px 0; border-bottom: 1px solid #ecefec; }
.host-artifacts li > div { display: grid; min-width: 0; gap: 4px; }
.host-artifacts strong { font-size: var(--workspace-caption); overflow-wrap: anywhere; }
.host-artifacts span { color: var(--host-muted); font-size: var(--workspace-caption); }
@media (max-width: 720px) {
  .machine-search { width: 100%; }
  .machine-search .center-query { flex: 1; }
  .host-status-bar button { padding-inline: 9px; }
  .host-button, .hosts-page select { min-height: 44px; }
  .host-facts, .host-run-facts { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .host-maintenance { align-items: flex-start; flex-direction: column; }
  .host-maintenance-actions { width: 100%; justify-content: flex-start; }
}
@media (max-width: 400px) {
  .host-status-bar button { padding-inline: 6px; font-size: 13px; }
  .host-summary { gap: 6px 12px; }
  .machine-search { gap: 6px; }
  .machine-search .ui-select { width: 107px; }
  .host-card { padding-inline: 14px; }
  .host-button { padding: 7px 10px; }
  .host-enrollment, .host-connect { padding: 12px; }
  .host-detail-summary { flex-wrap: wrap; }
}
@media (prefers-reduced-motion: reduce) { .host-button { transition: none; } .host-button:active:not(:disabled) { transform: none; } }

.hosts-page.host-drawer-layer { position: fixed; inset: 0; z-index: 105; display: flex; justify-content: flex-end; width: 100%; margin: 0; background: rgba(23, 38, 29, .32); }
.hosts-page.host-info-layer { z-index: 104; }
.host-drawer { display: flex; flex-direction: column; width: min(1360px, calc(100% - 72px)); height: 100dvh; min-width: 0; background: var(--surface); box-shadow: -12px 0 48px rgba(22, 48, 31, .14); outline: none; }
.host-info-drawer { width: min(480px, 100vw); border-left: 1px solid var(--border); box-shadow: -8px 0 32px rgba(17, 24, 20, .12); }
.host-info-header { display: flex; align-items: center; justify-content: space-between; gap: 12px; min-height: 62px; padding: 14px 24px; border-bottom: 1px solid var(--border-soft); }
.host-info-header h2 { font-size: 17px; font-weight: 600; color: #162e22; }
.host-info-body { flex: 1; min-height: 0; padding: 20px 24px 24px; overflow-y: auto; overscroll-behavior: contain; display: flex; flex-direction: column; gap: 14px; }
.host-info-title-row { display: flex; align-items: center; flex-wrap: wrap; gap: 8px 10px; }
.host-info-title-row h3 { font-size: 18px; font-weight: 600; letter-spacing: -0.01em; color: #142a1f; }
.source-pill { background: #f2f4f3; color: var(--muted); border: 1px solid #e4e8e5; padding: 1px 8px; border-radius: 999px; font-size: 12px; font-weight: 500; line-height: 18px; flex: none; }
.host-meta-card { display: grid; grid-template-columns: 80px minmax(0, 1fr); gap: 11px 14px; padding: 14px 16px; border-radius: 12px; background: #f7faf8; border: 1px solid #e6eee8; font-size: 13.5px; align-items: baseline; }
.host-meta-card dt { color: var(--host-muted); font-size: 13px; }
.host-meta-card dd { margin: 0; overflow-wrap: anywhere; font-variant-numeric: tabular-nums; }
.computer-name { font-weight: 600; color: #183d2a; letter-spacing: .02em; }
.dispatch-on { color: #007835; }
.host-session-alert { color: var(--state-failed); }
.host-identity { font-size: 13px; color: var(--host-muted); }
.host-identity summary { width: fit-content; padding: 5px 2px; cursor: pointer; }
.host-identity summary:hover { color: var(--action-green); }
.host-identity dl { display: grid; grid-template-columns: 68px minmax(0,1fr); align-items: baseline; gap: 10px 12px; margin: 8px 0 0; padding: 12px 14px; border: 1px solid var(--border-soft); border-radius: 10px; }
.host-identity dd { margin: 0; min-width: 0; overflow-wrap: anywhere; }
.host-identity code { color: #3c5246; font-size: 12px; user-select: all; }
.host-info-footer { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; padding: 14px 24px; border-top: 1px solid var(--border-soft); background: #fcfdfc; }
.host-info-footer .host-button { min-height: 38px; border-radius: 9px; padding: 0 14px; font-size: 13.5px; }
.host-info-footer .host-button.host-upgrade { border-color: #edbf34; background: #ffda59; color: #493500; font-weight: 600; gap: 5px; }
.host-info-footer .host-button.host-upgrade:hover:not(:disabled) { background: #ffce32; border-color: #d7a516; }
.host-button.danger-ghost { margin-right: auto; border-color: transparent; background: transparent; color: #b5422d; padding-inline: 8px; }
.host-button.danger-ghost:hover:not(:disabled) { background: var(--coral-soft); color: var(--state-failed); }
.run-drawer-heading { display: flex; align-items: center; justify-content: space-between; gap: 16px; padding: 18px 24px; border-bottom: 1px solid var(--host-border); }
.run-drawer-title { display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 12px; min-width: 0; }
.run-drawer-title h2 { font-size: 18px; overflow-wrap: anywhere; }
.run-drawer-title > span { color: var(--host-muted); font-size: var(--workspace-caption); white-space: nowrap; }
.run-drawer-heading .host-card-actions { flex-shrink: 0; }
.run-drawer-close { display: grid; place-items: center; width: 36px; height: 36px; padding: 0; border: 0; border-radius: 6px; background: transparent; color: var(--host-text); font: inherit; font-size: 25px; cursor: pointer; }
.run-drawer-close:hover { background: var(--host-soft); }
.run-drawer-body { flex: 1; min-height: 0; padding: 24px; overflow-y: auto; overscroll-behavior: contain; }
.run-drawer-body > .host-feedback { margin-bottom: 16px; }
.run-detail-layout { display: grid; grid-template-columns: 260px minmax(0, 1fr); gap: 24px; align-items: start; }
.run-context { min-width: 0; padding-right: 24px; border-right: 1px solid var(--host-border); }
.run-context .host-detail-summary { flex-direction: column; gap: 12px; }
.run-context .host-run-facts { grid-template-columns: 1fr; gap: 14px; }
.run-context .host-maintenance { flex-direction: column; align-items: stretch; padding: 12px; }
.run-context .host-maintenance-actions { justify-content: flex-start; }
.run-context .host-maintenance-actions .host-button { white-space: normal; }
.run-output { min-width: 0; }
.run-output :deep(.run-log) {
  --host-border: transparent;
  --host-soft: var(--log-background);
  --host-text: var(--log-foreground);
  --host-log-error: var(--log-error);
  color-scheme: dark;
  max-height: none;
  overflow: visible;
}
.run-output > h3 { margin-bottom: 16px; }
.run-preparation { margin-top: 12px; }
.run-preparation > summary { width: fit-content; color: var(--host-muted); cursor: pointer; font-size: var(--workspace-caption); }
.run-preparation[open] > summary { margin-bottom: 10px; }
.run-drawer-enter-active, .run-drawer-leave-active { transition: background-color 200ms ease; }
.run-drawer-enter-active .host-drawer, .run-drawer-leave-active .host-drawer { transition: transform 200ms ease; }
.run-drawer-enter-from, .run-drawer-leave-to { background-color: transparent !important; }
.run-drawer-enter-from .host-drawer, .run-drawer-leave-to .host-drawer { transform: translateX(100%); }
@media (max-width: 800px) {
  .host-drawer, .host-info-drawer { width: 100%; }
  .host-info-header, .host-info-body, .host-info-footer { padding-inline: 16px; }
  .run-drawer-heading { padding: 12px 16px; }
  .run-drawer-title { display: grid; }
  .run-drawer-body { padding: 16px; }
  .run-detail-layout { grid-template-columns: minmax(0, 1fr); gap: 24px; }
  .run-output { order: -1; }
  .run-context { padding: 20px 0 0; border-right: 0; border-top: 1px solid var(--host-border); }
  .run-context .host-run-facts { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .run-drawer-close { width: 44px; height: 44px; }
}
@media (prefers-reduced-motion: reduce) {
  .run-drawer-enter-active, .run-drawer-leave-active, .run-drawer-enter-active .host-drawer, .run-drawer-leave-active .host-drawer { transition: none; }
}
</style>

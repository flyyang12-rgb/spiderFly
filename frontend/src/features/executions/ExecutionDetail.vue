<script setup>
import { failureText } from '../../lib/today.js'
import { offline } from '../../lib/connection.js'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { maintenanceResult } from '../../maintenanceSummary'
import { useWorkspaceContext } from '../../workspace/context'
import MaintenanceLog from '../../MaintenanceLog.vue'
import FailureAdvice from './FailureAdvice.vue'
import CollectionProgress from './CollectionProgress.vue'
import { localErrorLog } from './runLog.js'

const {
  artifactDownload,
  artifactFiles,
  businessOutcomeLabel,
  cancelExecution,
  detail,
  detailFinished,
  downloadArtifact,
  formatDuration,
  formatFileSize,
  isAdmin,
  openExecution,
  requesterName,
  statusLabel,
  stoppingBusy,
  stoppingExecution,
  suspendExecutionDetail,
} = useWorkspaceContext()
const drawer = ref(null)
const closing = ref(false)
const failed = computed(() => ['timeout', 'failed'].includes(detail.value?.status))
const errorLog = computed(() => {
  const run = detail.value
  if (run.status === 'pending') return run.stderr
  return localErrorLog(run, run.result_source === 'result_json' ? run.result_message : '')
})
let previousFocus, previousInert, previousOverflow, shell, closeTimer
function close() {
  if (closing.value || stoppingExecution.value) return
  if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
    detail.value = null
    return
  }
  suspendExecutionDetail()
  closing.value = true
  closeTimer = window.setTimeout(() => detail.value = null, 180)
}
watch(() => detail.value?.id, () => {
  clearTimeout(closeTimer)
  closing.value = false
})
function keydown(event) {
  if (stoppingExecution.value) return
  if (event.key === 'Escape') { event.preventDefault(); event.stopPropagation(); close(); return }
  if (event.key !== 'Tab' || !drawer.value) return
  const controls = [...drawer.value.querySelectorAll('button:not(:disabled), a[href], summary, [tabindex="0"]')].filter(e => e.getClientRects().length)
  const first = controls[0], last = controls.at(-1), active = document.activeElement
  if (!first) { event.preventDefault(); drawer.value.focus() }
  else if (event.shiftKey && (active === first || !drawer.value.contains(active) || active === drawer.value)) { event.preventDefault(); last.focus() }
  else if (!event.shiftKey && (active === last || !drawer.value.contains(active))) { event.preventDefault(); first.focus() }
}
onMounted(async () => {
  previousFocus = document.activeElement
  shell = document.getElementById('app'); previousInert = shell?.inert
  previousOverflow = document.body.style.overflow
  if (shell) shell.inert = true
  document.body.style.overflow = 'hidden'
  document.addEventListener('keydown', keydown)
  await nextTick(); drawer.value?.focus()
})
onBeforeUnmount(() => {
  clearTimeout(closeTimer)
  document.removeEventListener('keydown', keydown)
  if (shell) shell.inert = previousInert
  document.body.style.overflow = previousOverflow
  previousFocus?.isConnected && previousFocus.focus({ preventScroll: true })
})
</script>

<template>
  <Teleport to="body"><div class="execution-drawer-layer" @mousedown.self="close" :class="{ closing }">
    <section ref="drawer" class="modal log-modal execution-drawer" role="dialog" aria-modal="true" aria-label="执行日志" tabindex="-1">
      <header>
        <div>
          <span class="execution-id">运行 #{{ detail.id }}</span>
          <h2>{{ detail.task_name }}</h2>
        </div>
        <button class="modal-close" type="button" aria-label="关闭" @click="close">×</button>
      </header>
      <div class="execution-summary">
        <span class="status-badge"
          ><i class="status-dot" :class="detail.status"></i>{{ statusLabel(detail.status) }}</span
        >
        <span v-if="detail.status === 'pending'"
          >队列 <strong>第 {{ detail.queue_position || '—' }} 位</strong></span
        >
        <span
          >发起人 <strong>{{ requesterName(detail) }}</strong></span
        >
        <span v-if="detail.duration_ms != null"
          >耗时 <strong>{{ formatDuration(detail.duration_ms) }}</strong></span
        >
        <span v-if="detail.exit_code != null"
          >退出码 <code>{{ detail.exit_code }}</code></span
        >
        <span v-if="detail.business_outcome && detail.result_source !== 'result_json'"
          >脚本结果 <strong>{{ businessOutcomeLabel(detail.business_outcome) }}</strong></span
        >
        <template v-if="detail.project_entry">
          <span>项目入口 <strong>{{ detail.project_entry }}</strong></span>
          <span>项目版本 <code>{{ detail.project_version }}</code></span>
        </template>
      </div>
      <div class="modal-body log-body">
        <FailureAdvice v-if="failed" :reason="failureText(detail, errorLog)" :pending="detail.failure_pending" />
        <div v-if="failed && errorLog">
          <span class="log-label danger-text">错误日志</span>
          <pre class="error-log" tabindex="0">{{ errorLog }}</pre>
        </div>
        <CollectionProgress v-if="detail.collection_progress" :progress="detail.collection_progress" :status="detail.status" />
        <div
          v-if="detail.maintenance"
          class="notice execution-maintenance"
          :class="
            detail.maintenance.status === 'activated' &&
            !['failed', 'timeout', 'cancelled'].includes(detail.maintenance.rerun_status)
              ? 'info'
              : 'warning'
          "
        >
          <span class="notice-icon">{{ detail.maintenance.rerun_status === 'success' ? '✓' : 'i' }}</span>
          <div class="execution-maintenance-content">
            <strong>{{
              detail.maintenance.status === 'activated'
                ? maintenanceResult(detail.maintenance) + ' · v' + detail.maintenance.version
                : detail.maintenance.ended_at
                  ? '维护结果'
                  : '正在自动修复'
            }}</strong>
            <MaintenanceLog
              compact
              :job="detail.maintenance"
              :execution-id="detail.id"
              @open-execution="(id) => openExecution({ id })"
            />
          </div>
        </div>
        <div v-if="detail.status === 'pending' && detail.error_message" class="notice info">
          <span class="notice-icon">i</span>
          <div>
            <span>{{ detail.error_message }}</span>
          </div>
        </div>
        <div
          v-if="detail.result_source === 'result_json'"
          class="notice"
          :class="detail.business_outcome === 'success' ? 'info' : 'warning'"
        >
          <span class="notice-icon">{{ detail.business_outcome === 'success' ? '✓' : '!' }}</span>
          <div>
            <strong>{{ businessOutcomeLabel(detail.business_outcome) }}<template v-if="detail.result_code"> · {{ detail.result_code }}</template></strong>
            <small v-if="detail.result_message && !errorLog.includes(detail.result_message)">{{ detail.result_message }}</small>
            <small v-if="detail.retryable != null">建议重试：{{ detail.retryable ? '是' : '否' }}</small>
            <small v-if="detail.manual_code">人工处理编码：{{ detail.manual_code }}</small>
            <small v-if="detail.manual_action_url"
              ><a :href="detail.manual_action_url" target="_blank" rel="noopener noreferrer"
                >打开人工处理链接</a
              ></small
            >
          </div>
        </div>
        <div v-if="detailFinished && (artifactFiles.length || detail.artifacts?.error || detail.artifacts?.truncated || artifactDownload.message)" class="execution-artifacts">
          <div class="artifact-heading">
            <span class="log-label">本次文件</span
            ><small v-if="artifactFiles.length > 1">共 {{ artifactFiles.length }} 个</small>
          </div>
          <template v-if="detail.artifacts">
            <ul v-if="artifactFiles.length" class="artifact-list">
              <li v-for="file in artifactFiles" :key="file.path" class="artifact-row">
                <div class="artifact-info">
                  <span class="artifact-path">{{ file.path }}</span
                  ><small>{{ formatFileSize(file.size_bytes) }}</small>
                </div>
                <button
                  class="button secondary compact"
                  type="button"
                  :disabled="offline || artifactDownload.busy"
                  :aria-label="'下载 ' + file.path"
                  @click="downloadArtifact(file)"
                >
                  {{ artifactDownload.busy && artifactDownload.path === file.path ? '准备下载…' : '下载' }}
                </button>
              </li>
            </ul>
            <p v-if="detail.artifacts.error" class="artifact-message danger-text">文件读取失败，请刷新</p>
            <p v-if="detail.artifacts.truncated" class="artifact-message">仅显示部分文件</p>
          </template>
          <p
            v-if="artifactDownload.message"
            class="artifact-message"
            :class="{ 'danger-text': artifactDownload.error }"
            role="status"
          >
            {{ artifactDownload.message }}
          </p>
        </div>
        <div v-if="detail.stdout || !(detail.stderr || detail.error_message)">
          <span class="log-label">运行日志</span>
          <pre tabindex="0">{{
            detail.stdout || (['pending', 'running'].includes(detail.status) ? '等待日志…' : '暂无日志')
          }}</pre>
        </div>
        <div v-if="!failed && errorLog">
          <span class="log-label danger-text">错误日志</span>
          <pre class="error-log" tabindex="0">{{ errorLog }}</pre>
        </div>
      </div>
      <footer v-if="detail.status === 'pending' || (detail.status === 'running' && isAdmin)">
        <button
          v-if="detail.status === 'pending'"
          class="button danger"
          type="button"
          @click="cancelExecution(detail)"
         :disabled="offline">
          取消排队
        </button>
        <button
          v-if="detail.status === 'running' && isAdmin"
          class="button danger"
          type="button"
          :disabled="offline || (detail.stop_requested || stoppingBusy)"
          @click="stoppingExecution = { ...detail }"
        >
          {{ detail.stop_requested ? '正在停止…' : '强制停止' }}
        </button>
        <button class="button secondary" type="button" @click="close">关闭</button>
      </footer>
    </section>
  </div></Teleport>
</template>

<style scoped>
.execution-drawer-layer{position:fixed;inset:0;z-index:100;display:flex;justify-content:flex-end;background:#17261d52;animation:execution-backdrop 180ms ease-out}
.execution-drawer{width:min(960px,calc(100% - 72px));height:100dvh;max-height:none;border:0;border-radius:0;box-shadow:-12px 0 48px #16301f24;outline:none;animation:execution-slide 180ms ease-out}
.execution-drawer pre {
  background: var(--log-background);
  color: var(--log-foreground);
  border: 0;
  color-scheme: dark;
  max-height: none;
  min-height: 60px;
  overflow: visible;
  overflow-wrap: anywhere;
}
.execution-drawer pre.error-log { color: var(--log-error); }
.execution-drawer-layer.closing { pointer-events:none; animation:execution-backdrop 180ms ease-in reverse forwards }
.closing .execution-drawer { animation:execution-slide 180ms ease-in reverse forwards }
.execution-drawer h2, .execution-summary { overflow-wrap:anywhere }
.execution-drawer>header{align-items:center}.execution-drawer .modal-body{align-content:start;grid-template-columns:minmax(0,1fr)}
@keyframes execution-slide{from{transform:translateX(100%)}to{transform:translateX(0)}}@keyframes execution-backdrop{from{background:transparent}}
@media(max-width:720px){.execution-drawer{width:100%}.execution-drawer>header,.execution-drawer .modal-body{padding:16px}}
@media(prefers-reduced-motion:reduce){.execution-drawer-layer,.execution-drawer,.execution-drawer-layer.closing,.closing .execution-drawer{animation:none}}

.execution-id { display: block; margin-bottom: 4px; color: var(--muted); font-size: var(--workspace-caption); }
.execution-maintenance{align-items:flex-start;padding:12px 14px;gap:10px}
.execution-maintenance .notice-icon{margin-top:1px}
.execution-maintenance-content{display:flex;flex-wrap:wrap;align-items:baseline;gap:6px 18px;min-width:0;flex:1}
.execution-maintenance-content>strong{font-size: var(--workspace-body);line-height:1.6}
.execution-maintenance-content>.maintenance-log{flex:1;min-width:180px}
</style>

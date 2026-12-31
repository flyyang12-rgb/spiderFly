<script setup>
import { buildT3DebugPrompt, hasValidAnalysis, useLocalT3 } from '../../lib/localT3'
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { request } from '../../lib/api'
import { lastUpdate, offline } from '../../lib/connection'
import { compactTime, formatDuration, formatTime, programStatusLabel, publicTableLabel, shanghaiDateKey,
  sourceLabel, tableLabel, taskOwnerName, timestampOf } from '../../lib/format'
import { useWorkspaceContext } from '../../workspace/context'
import WorkspaceIcon from '../../components/WorkspaceIcon.vue'
import RunStatusBadge from '../../components/RunStatusBadge.vue'
import EgoAvatar from '../../components/EgoAvatar.vue'
import HarnessIcon from '../localAutomations/HarnessIcon.vue'
import TaskHostStatus from './TaskHostStatus.vue'
import TaskRunLog from './TaskRunLog.vue'
import { useToday } from '../../workspace/useToday'
import FailureAdvice from '../executions/FailureAdvice.vue'
import { resolutionKey, failureText, isFailureStatus } from '../../lib/today'
import IssueResolutionBanner from '../../components/IssueResolutionBanner.vue'
import { copyText, maintenanceNote, plainText, projectUrl } from '../localAutomations/watches'
import RepairObservation from '../localAutomations/RepairObservation.vue'
import { localErrorLog, remoteLogBlocks } from '../executions/runLog.js'
import { taskDetailFields } from './taskDescription'

const props = defineProps({ initialRun:Object, task: { type: Object, required: true }, nextRun: { type: String, required: true } })
const emit = defineEmits(['close', 'view-run'])
const { handleSessionExpired, isAdmin, me, openEdit, taskIsActive, envStatusLabel, rebuildTaskEnvironment, runTask, showToast } = useWorkspaceContext()
const { ready, openProject: openT3, debugLabel, debugProject } = useLocalT3(showToast)
const manualCopy = ref(null)
const dialog = ref(null)
const closing = ref(false)
const activity = ref(null)
const loading = ref(false)
const error = ref('')
const copying = ref(false)
const copiedBadge = ref(false)
let copiedTimer
const today = useToday()
const current = computed(() => today.python.get(props.task.id))
const expanded = ref('')
const recent = ref(false)
const failure = computed(() => activity.value?.failure)
const description = computed(() => taskDetailFields(props.task))
const folder = computed(() => description.value.project.split(/[\\/]+/).filter(Boolean).at(-1) || '')
const projectLink = computed(() => projectUrl(description.value.project))
const runKey = run => run.kind + ':' + run.id
const autoExpanded = ref(false)
const canView = run => run.kind === 'local' || isAdmin.value
const status = run => run.status === 'queued' ? '排队中' : programStatusLabel(run.status)
function compactDuration(ms) {
  if (ms == null) return ''
  const sec = Math.max(0, Number(ms) || 0) / 1000
  if (sec < 1) return '<1秒'
  if (sec < 10) return Number(sec.toFixed(1)) + '秒'
  const total = Math.round(sec)
  if (total < 60) return total + '秒'
  const m = Math.floor(total / 60), s = total % 60
  return s ? `${m}分${s}秒` : `${m}分钟`
}
const runs = computed(() => {
  const latest = activity.value?.items || []
  if (recent.value) return latest
  const all = new Map()
  for (const run of [...latest, ...today.items.filter(r => r.task_id === props.task.id)]) {
    const time = run.started_at || run.recorded_at || run.created_at
    if (shanghaiDateKey(time) === today.day) all.set(runKey(run), { ...run, recorded_at:time })
  }
  return [...all.values()].sort((a,b) => timestampOf(b.recorded_at) - timestampOf(a.recorded_at) || b.id-a.id)
})
watch([runs, recent], ([list, isRecent]) => {
  if (isRecent || autoExpanded.value || !list.length) return
  const preferred = props.initialRun || (current.value?.issue && current.value.run)
  const target = (preferred && canView(preferred) && list.find(r => runKey(r) === runKey(preferred)))
    || list.find(canView)
  if (target) {
    expanded.value = runKey(target)
    autoExpanded.value = true
  }
}, { immediate: true })
function failureFor(run) {
  return run && failure.value && runKey(run) === runKey(failure.value) ? failure.value : null
}
const matchingFailure = computed(() => failureFor(current.value?.run))
// 已在运行的主控仍可能返回旧提示，保留原始维护记录。
function displayRepair(repair) {
  if (repair?.label === '需人工处理' && repair.note === '该次运行因旧版源码检查转人工。新运行按实际执行版本排错。') {
    return { ...repair, note: '版本不一致，未启动自动修复，请人工处理。' }
  }
  return repair
}
const maintenance = computed(() => displayRepair(matchingFailure.value?.local_repair))
const historicalFailure = computed(() => {
  const run = runs.value.find(item => runKey(item) === expanded.value)
  if (!run || !canView(run) || !isFailureStatus(run.status)) return null
  return current.value?.run && runKey(current.value.run) === expanded.value ? null : run
})
const setting = computed(() => activity.value?.maintenance)
const reason = computed(() => matchingFailure.value?.failure_reason || current.value?.run?.failure_reason ||
  failureText(matchingFailure.value, current.value?.hint))
const repairNote = computed(() => maintenanceNote(reason.value, maintenance.value))
const showRepairAction = computed(() => {
  const repair = maintenance.value
  if (!repair?.label || repair.label === '失败') return false
  return !setting.value || !!repair.title
})
const blocked = computed(() => offline.value || taskIsActive(props.task))
const runDisabledReason = computed(() => {
  if (offline.value) return '连接已中断'
  if (taskIsActive(props.task)) return '任务正在运行中'
  if (!props.task.enabled) return '任务已停用，请先启用'
  if (props.task.target_host_id && !isAdmin.value) return '仅管理员可运行远程任务'
  if (!props.task.target_host_id && props.task.environment_status !== 'ready') return '执行环境尚未就绪'
  return ''
})
const resolveKey = computed(() => resolutionKey(current.value?.issueSource, current.value?.issueRunKey))
const resolving = computed(() => Boolean(resolveKey.value && today.resolvingKey === resolveKey.value))
async function markResolved() {
  if (offline.value || resolving.value || !current.value?.issueRunKey) return
  try {
    const saved = await today.resolveIssue({
      source: current.value.issueSource,
      runKey: current.value.issueRunKey,
      name: props.task.name,
    })
    if (!saved) return
    showToast('success', '已标记为今日已处理（全员可见），可随时撤销')
  } catch (e) {
    if (e.status !== 401) showToast('error', e.message || '标记已处理失败')
  }
}
function launch(action) {
  emit('close')
  action(props.task)
}
async function readFailureExcerpt(run, canViewRun, signal) {
  if (!run || !canViewRun || offline.value) return { ok: true, excerpt: '' }
  try {
    const data = await request((run.kind === 'remote' ? '/remote-runs/' : '/executions/') + run.id, { signal })
    if (signal.aborted || unmounted) return { ok: false, excerpt: '' }
    if (run.kind === 'remote') {
      const blocks = remoteLogBlocks(data?.events)
      return { ok: true, excerpt: blocks.map(b => b.text).filter(Boolean).join('\n').trim() }
    }
    const err = localErrorLog(data || {})
    const out = (data?.stdout || '').trim()
    return { ok: true, excerpt: [out, err].filter(Boolean).join('\n').trim() }
  } catch (e) {
    if (signal.aborted || unmounted) return { ok: false, excerpt: '' }
    if (e.status === 401) {
      handleSessionExpired()
      return { ok: false, excerpt: '' }
    }
    return { ok: true, excerpt: '' }
  }
}
async function copyFailure({ openProject = false, history = null } = {}) {
  if (copying.value || closing.value || unmounted) return
  const owner = me.value?.id
  const run = history || current.value?.run
  const detail = failureFor(run)
  const snapshot = {
    taskName: props.task.name,
    run: run ? { ...run } : null,
    canViewRun: Boolean(run && canView(run)),
    summary: plainText(history ? failureText(detail || run) : reason.value),
    projectPath: openProject && projectLink.value ? description.value.project : '',
    url: openProject ? projectLink.value : '',
  }
  const useT3 = ready(snapshot.projectPath)
  copyController?.abort()
  const activeController = copyController = new AbortController()
  const { signal } = activeController
  copying.value = true
  try {
    // The backend freezes membership before the run starts. Unmanaged runs keep the original button.
    if (snapshot.run && (detail?.local_repair || !detail)) {
      const { kind, id } = snapshot.run
      const { repair } = await request('/local-t3/maintenance/' + (kind || 'local') + '/' + id, { signal })
        .catch(error => {
          if (error.status === 404 && !detail?.local_repair) return {}
          throw error
        })
      if (signal.aborted || unmounted || closing.value || me.value?.id !== owner) return
      if (repair) {
        if (detail) detail.local_repair = repair
        const activeRepair = Boolean(repair.title) || ['等待排错', 'T3 排错中', '待核验', '原机验证中', '需核对原对话'].includes(repair.label)
        if (!openProject || activeRepair) {
          manualCopy.value = repair.title ? { title: repair.title } : null
          const { label, note } = displayRepair(repair)
          const message = label === '需人工处理' && note?.includes('请人工处理')
            ? note : [label, note, repair.title && '下方可复制原对话标题'].filter(Boolean).join('，')
          showToast('info', message, '', { target: dialog.value })
          return
        }
      }
    }
    const result = hasValidAnalysis(snapshot.summary)
      ? { ok: true, excerpt: '' }
      : await readFailureExcerpt(snapshot.run, snapshot.canViewRun, signal)
    if (!result.ok || signal.aborted || unmounted || closing.value || me.value?.id !== owner) return
    const active = () => !signal.aborted && !unmounted && !closing.value && me.value?.id === owner
    const details = { name: snapshot.taskName, analysis: snapshot.summary, excerpt: result.excerpt }
    manualCopy.value = null
    if (useT3) {
      await debugProject(snapshot.projectPath, details, {
        active,
        close: () => emit('close'),
        manual: prompt => { manualCopy.value = { prompt } },
      })
      return
    }
    const text = buildT3DebugPrompt(snapshot.projectPath, details)
    const copied = await copyText(text)
    if (!active()) return
    if (!copied) {
      manualCopy.value = { prompt: text }
      showToast('error', '复制失败，请手动复制', '', { target: dialog.value })
      return
    }
    if (snapshot.url) {
      emit('close')
      showToast('success', '已复制排错指令，正在打开 Codex')
      window.location.href = snapshot.url
      return
    }
    copiedBadge.value = true
    clearTimeout(copiedTimer)
    copiedTimer = window.setTimeout(() => { copiedBadge.value = false }, 2200)
    showToast('success', '已复制异常', '', { target: dialog.value })
  } catch {
    if (!signal.aborted && !unmounted) showToast('error', '请先核对维护状态，未重复发送', '', { target: dialog.value })
  } finally {
    if (copyController === activeController) {
      copyController = null
      copying.value = false
    }
  }
}
watch(() => today.day, () => { expanded.value = ''; autoExpanded.value = false; recent.value = false; load() })
let previousFocus
let previousOverflow
let controller
let copyController
let closeTimer
let unmounted = false
let fetchedAt = 0

watch(() => historicalFailure.value ? runKey(historicalFailure.value) : current.value?.issueRunKey, () => {
  copyController?.abort()
  manualCopy.value = null
  copiedBadge.value = false
})

function refreshMaintenance(result) {
  // A poll started before the switch changed must not restore the previous value.
  controller?.abort()
  loading.value = false
  if (result && activity.value) activity.value.maintenance = result
  load()
}

async function load() {
  if (offline.value || closing.value || loading.value) return
  controller = new AbortController()
  const { signal } = controller
  loading.value = true
  try {
    const result = await request('/tasks/' + props.task.id + '/activity', { signal })
    if (signal.aborted) return
    activity.value = result
    if (!runs.value.some(item => runKey(item) === expanded.value)) expanded.value = ''
    fetchedAt = Date.now()
    error.value = ''
  } catch (failure) {
    if (signal.aborted) return
    if (failure.status === 401) handleSessionExpired()
    else error.value = failure.message || '运行记录读取失败'
  } finally {
    if (!signal.aborted) loading.value = false
  }
}

// Reuse the workspace refresh cycle. Never fetch per-row history for a closed drawer.
watch(lastUpdate, () => { if (Date.now() - fetchedAt >= 15000) load() })
watch([offline, () => props.task.last_status, () => props.task.next_run_at], load)

function close() {
  if (closing.value) return
  controller?.abort()
  copyController?.abort()
  if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
    emit('close')
    return
  }
  closing.value = true
  closeTimer = window.setTimeout(() => emit('close'), 180)
}

function backdropClick(event) {
  if (event.target === dialog.value && event.clientX < dialog.value.getBoundingClientRect().left) close()
}

function trapFocus(event) {
  const nodes = [...dialog.value.querySelectorAll('button:not(:disabled), a[href], [tabindex="0"], summary')]
    .filter(el => el.getClientRects().length)
  const first = nodes[0], last = nodes.at(-1)
  if (event.shiftKey ? document.activeElement === first : document.activeElement === last) {
    event.preventDefault()
    const target = event.shiftKey ? last : first
    target.focus()
  }
}

onMounted(() => {
  previousFocus = document.activeElement
  previousOverflow = document.body.style.overflow
  document.body.style.overflow = 'hidden'
  dialog.value.showModal()
  dialog.value.focus({ preventScroll: true })
  load()
})
onBeforeUnmount(() => {
  unmounted = true
  controller?.abort()
  copyController?.abort()
  clearTimeout(closeTimer)
  clearTimeout(copiedTimer)
  dialog.value?.close()
  document.body.style.overflow = previousOverflow
  nextTick(() => { if (previousFocus?.isConnected) previousFocus.focus({ preventScroll: true }) })
})
</script>

<template>
  <Teleport to="body">
    <dialog ref="dialog" class="modal task-drawer" :class="{ closing }" tabindex="-1" aria-labelledby="task-detail-heading"
      @cancel.prevent="close" @keydown.esc.stop @keydown.tab="trapFocus" @click="backdropClick">
      <header>
        <h2 id="task-detail-heading">任务详情</h2>
        <div class="drawer-header-actions">
          <button type="button" class="header-edit-btn" :disabled="blocked" @click="launch(openEdit)">编辑任务</button>
          <span class="header-divider" aria-hidden="true"></span>
          <button type="button" class="modal-close" aria-label="关闭任务详情" @click="close">×</button>
        </div>
      </header>
      <div class="modal-body task-detail-body">
        <section class="task-profile" aria-label="基本信息">
          <div class="task-title-row">
            <h3 class="task-title"><HarnessIcon family="python" /><span>{{ task.name }}</span></h3>
            <span class="source-pill">Python</span>
            <span v-if="!task.enabled" class="disabled-tag">已停用</span>
          </div>
          <dl class="meta-card">
            <dt>执行电脑</dt>
            <dd><TaskHostStatus :task="task" inline /></dd>
            <dt>Ego 账号</dt>
            <dd v-if="task.ego_profiles?.length" class="ego-detail-list">
              <span v-for="name in task.ego_profiles" :key="name" class="ego-detail-chip">
                <EgoAvatar :name="name" :size="16" />
                <span>{{ name }}</span>
              </span>
            </dd>
            <dd v-else class="meta-empty">-</dd>
            <dt>执行程序</dt>
            <dd>{{ task.project_entry || task.script_filename || '—' }}</dd>
            <template v-if="!task.target_host_id && task.environment_status && task.environment_status !== 'ready'">
              <dt>运行环境</dt>
              <dd>{{ envStatusLabel(task.environment_status) }}
                <span v-if="task.environment_status === 'failed'" class="danger-text">{{ task.environment_error }}</span>
                <button v-if="isAdmin && task.environment_status === 'failed'" type="button" class="text-button"
                  :disabled="offline" @click="rebuildTaskEnvironment(task)">修复环境</button>
              </dd>
            </template>
            <dt>负责人</dt>
            <dd>{{ taskOwnerName(task) }}</dd>
            <dt>关联数据表</dt>
            <dd v-if="description.tables.length" class="related-tables">
              <span v-for="table in description.tables" :key="table" :title="table">{{ description.tables.length === 1 ? tableLabel(table) : publicTableLabel(table) }}</span>
            </dd>
            <dd v-else class="meta-empty">-</dd>
            <dt>项目目录</dt>
            <dd v-if="folder && projectLink">
              <a class="meta-project-link" :href="projectLink" @click="openT3($event, description.project)" :title="'打开项目 · ' + description.project">
                <WorkspaceIcon name="folder" /><span>{{ folder }}</span>
              </a>
            </dd>
            <dd v-else-if="folder" :title="description.project">{{ folder }}</dd>
            <dd v-else class="meta-empty">-</dd>
          </dl>
          <IssueResolutionBanner :entry="current" :name="task.name" />
          <FailureAdvice v-if="current.issue" :reason="reason"
            :pending="matchingFailure?.failure_pending ?? current.run?.failure_pending" />
          <RepairObservation v-if="setting || (current.issue && maintenance?.label)" :key="task.id"
            :endpoint="setting ? '/local-t3/tasks/' + task.id + '/maintenance' : undefined"
            :note="(current.issue && repairNote) || setting?.hint || ''"
            :revision="setting?.revision" :enabled="setting?.enabled" :disabled="setting?.version !== task.version"
            :label="setting && (setting.trial_label || (current.issue ? maintenance?.label : undefined))" @refresh="refreshMaintenance" @expired="handleSessionExpired">
            <template v-if="current.issue && maintenance?.label === '失败'" #default>
              <button type="button" class="repair-failed" aria-label="维护失败，查看详情"
                :title="maintenance.note || '维护失败'" :disabled="copying" @click="copyFailure()">
                <RunStatusBadge status="failed">失败</RunStatusBadge>
              </button>
            </template>
            <template v-if="current.issue && showRepairAction" #action>
              <button type="button" class="plain" :disabled="copying"
                :title="maintenance.note || maintenance.label" @click="copyFailure()">{{ setting ? '查看原对话标题' : maintenance.label }}</button>
            </template>
          </RepairObservation>
        </section>

        <div v-if="offline || error" class="load-error" role="alert">
          <span>{{ offline ? '连接中断' : error }}{{ activity ? '，当前显示上次读取的记录' : '' }}</span>
          <button v-if="!offline" type="button" class="text-button" :disabled="loading" @click="load">重试</button>
        </div>
        <p v-else-if="!activity" role="status">正在读取运行记录…</p>
        <template v-if="activity">
          <section aria-label="最近运行">
            <div class="detail-heading"><h3>{{ recent ? '最近运行记录' : '今日运行记录' }}</h3>
              <button type="button" class="history-toggle" @click="recent=!recent; expanded=''">
                <span>{{ recent ? '返回今日' : '最近记录' }}</span>
                <svg v-if="!recent" viewBox="0 0 16 16" aria-hidden="true"><path d="m6 3.5 4.5 4.5L6 12.5" /></svg>
              </button>
            </div>
            <p v-if="!runs.length" class="empty-history">{{ recent ? '暂无运行记录' : '今日暂无运行记录' }}</p>
            <div v-else class="history-wrap" aria-label="任务最近运行">
              <article v-for="run in runs" :key="runKey(run)" class="run-row" :class="{ opened: expanded === runKey(run) }">
                <div class="record" :class="{ clickable: canView(run) }" @click="canView(run) && (expanded = expanded === runKey(run) ? '' : runKey(run))">
                  <span class="run-time">{{ run.started_at ? (recent ? formatTime(run.started_at) : compactTime(run.started_at,{showToday:false})) : '未开始' }}</span>
                  <span class="run-badge" :class="run.status">{{ status(run) }}</span>
                  <span class="run-meta">{{ [compactDuration(run.duration_ms), sourceLabel(run.trigger_source)].filter(Boolean).join(' · ') }}</span>
                  <button v-if="canView(run)" type="button" class="plain" :aria-expanded="expanded === runKey(run)" @click.stop="expanded = expanded === runKey(run) ? '' : runKey(run)">
                    {{ expanded === runKey(run) ? '收起' : '查看日志' }}
                  </button>
                  <span v-else class="restricted">仅管理员</span>
                </div>
                <TaskRunLog v-if="canView(run) && expanded === runKey(run)" :run="run" />
              </article>
            </div>
          </section>
        </template>
      </div>
      <textarea v-if="manualCopy" :value="manualCopy.title || manualCopy.prompt"
        :aria-label="manualCopy.title ? '原对话标题' : '手动复制异常信息'" readonly @focus="$event.target.select()"></textarea>
      <footer :class="{ 'issue-actions': current.issue && !historicalFailure }">
        <template v-if="!historicalFailure">
          <a v-if="projectLink" class="button" :class="current.issue ? 'footer-link' : 'secondary footer-icon-btn footer-project'"
            :href="projectLink" @click="openT3($event, description.project)" :title="description.project">
            <WorkspaceIcon v-if="!current.issue" name="folder" />打开项目
          </a>
          <button v-if="current.issue && current.issueRunKey" class="button secondary" :disabled="offline || resolving" @click="markResolved">{{ resolving ? '处理中…' : '标记已处理' }}</button>
          <button v-if="taskIsActive(task) && (!task.active_remote_run_id || isAdmin)" class="button" :class="current.issue ? 'secondary' : 'primary'"
            :disabled="offline" @click="launch(row => emit('view-run', row))">查看运行</button>
          <button v-else-if="!taskIsActive(task)" class="button" :class="current.issue ? 'secondary' : 'primary'"
            :disabled="resolving || Boolean(runDisabledReason)"
            :title="runDisabledReason || undefined" @click="launch(runTask)">{{ current.issue ? '重新运行' : '运行任务' }}</button>
        </template>
        <button v-if="historicalFailure || current.issue" type="button" class="button primary footer-icon-btn"
          :title="!historicalFailure && maintenance ? '查看本次自动维护进度和原对话，不重复发起排错' : undefined"
          :disabled="copying" @click="copyFailure({ openProject: !!projectLink, history: historicalFailure })">
          <template v-if="projectLink">
            <WorkspaceIcon name="folder" />{{ ready(description.project) ? debugLabel(copying) : copying ? '准备中…' : '复制并打开' }}
          </template>
          <template v-else>{{ copiedBadge ? '已复制异常' : copying ? '复制中…' : '复制异常' }}</template>
        </button>
      </footer>
    </dialog>
  </Teleport>
</template>

<style scoped>
.task-drawer {
  position: fixed; inset: 0 0 0 auto; width: min(572px, 100vw); max-width: 100vw; height: 100dvh; max-height: 100dvh;
  padding: 0; margin: 0; grid-template-rows: auto minmax(0, 1fr) auto; border: 0; border-left: 1px solid var(--border);
  border-radius: 0; box-shadow: -8px 0 32px rgba(17,24,20,.1); outline: none; animation: task-slide 200ms ease-out;
}
.task-drawer:not([open]) { display: none; }
.task-drawer::backdrop { background: rgba(17,24,20,.42); animation: task-fade 200ms ease-out; }
.task-drawer.closing { pointer-events: none; animation: task-return 180ms ease-in forwards; }
.task-drawer.closing::backdrop { animation: task-fade 180ms ease-in reverse forwards; }
.task-drawer > header { display: flex; align-items: center; justify-content: space-between; gap: 12px; min-height: 62px; padding: 14px 24px; border-bottom: 1px solid var(--border-soft); }
.task-drawer h2 { font-size: 17px; font-weight: 600; color: #162e22; }
.drawer-header-actions { display: flex; align-items: center; gap: 8px; }
.header-edit-btn {
  height: 32px; padding: 0 10px; border: 1px solid transparent; border-radius: 8px;
  background: transparent; color: #486053; font: inherit; font-size: 13px; font-weight: 500; cursor: pointer;
  transition: background-color 140ms ease, color 140ms ease;
}
.header-edit-btn:hover:not(:disabled) { background: #eef5f0; color: var(--brand-strong); }
.header-edit-btn:disabled { opacity: 0.45; cursor: not-allowed; }
.header-divider { width: 1px; height: 16px; background: var(--border); }
.task-drawer .modal-close { border-radius: 8px; color: #5c7065; }
.task-drawer .modal-close:hover { background: #f0f4f1; color: var(--ink); }
.task-detail-body { grid-template-columns: minmax(0, 1fr); grid-auto-rows: max-content; min-height: 0; align-content: start; padding: 20px 24px 24px; gap: 20px; color: var(--ink); font-size: 14px; font-variant-numeric: tabular-nums; }
.task-detail-body :is(h3, p, dl, dd) { margin: 0; overflow-wrap: anywhere; }
.task-detail-body h3 { font-size: 14.5px; font-weight: 600; color: #1c3327; }
.detail-heading, .load-error { display: flex; align-items: center; justify-content: space-between; gap: 10px; }
.task-title-row { display: flex; align-items: center; flex-wrap: wrap; gap: 6px 10px; }
.task-detail-body .task-title { display: inline-flex; align-items: center; gap: 7px; font-size: 18px; font-weight: 600; letter-spacing: -0.01em; color: #142a1f; min-width: 0; }
.task-profile .task-log { margin-top: 14px; border-radius: 10px; }
.source-pill { background: #f2f4f3; color: var(--muted); border: 1px solid #e4e8e5; padding: 1px 8px; border-radius: 999px; font-size: 12px; font-weight: 500; line-height: 18px; flex: none; }
.disabled-tag { background: #f2f4f3; color: var(--muted); padding: 1px 8px; border-radius: 999px; font-size: 12px; flex: none; }
.task-detail-body .meta-card {
  display: grid; grid-template-columns: 78px minmax(0, 1fr); gap: 11px 14px; margin: 14px 0 0;
  padding: 13px 16px; border-radius: 12px; background: #f7faf8; border: 1px solid #e6eee8;
  font-size: 13.5px; align-items: baseline;
}
.meta-empty { color: var(--muted); }
.meta-card dd { overflow-wrap:anywhere }
.meta-project-link {
  display: inline-flex; align-items: center; gap: 5px; max-width: 100%;
  color: var(--brand-strong); text-decoration: none; font-weight: 500;
}
.meta-project-link:hover { text-decoration: underline; text-underline-offset: 3px; }
.meta-project-link svg { width: 15px; height: 15px; flex: none; }
.meta-project-link span { overflow-wrap: anywhere; }
.task-drawer footer {
  display: flex; gap: 10px; align-items: center; justify-content: flex-end;
  border-top: 1px solid var(--border-soft); background: #fcfdfc; padding: 14px 24px; flex-wrap: wrap;
}
.task-drawer footer .button { min-height: 38px; border-radius: 9px; padding-inline: 15px; font-size: 13.5px; }
.repair-failed { margin-right: auto; border: 0; padding: 0; background: transparent; display: flex; align-items: center; min-height: 38px; }
.repair-failed:hover { filter: brightness(.96); }
.footer-icon-btn { display: inline-flex; align-items: center; gap: 6px; }
.footer-project { margin-right: auto; text-decoration: none; color: #243b2f; }
.footer-project:hover:not(:disabled) { border-color: #b7d7c3; background: #f2faf5; color: var(--brand-strong); }
.footer-icon-btn svg { width: 15px; height: 15px; flex: none; }
.history-toggle {
  display: inline-flex; align-items: center; gap: 3px; border: 0; background: transparent;
  padding: 4px 8px; border-radius: 7px; color: var(--brand-strong); font: inherit; font-size: 13px; font-weight: 500; cursor: pointer;
  transition: background-color 140ms ease;
}
.history-toggle:hover { background: #edf6f0; }
.history-toggle svg { width: 14px; height: 14px; fill: none; stroke: currentColor; stroke-width: 1.8; stroke-linecap: round; stroke-linejoin: round; }
.history-wrap { border-top: 1px solid var(--border-soft); }
.run-row { padding: 12px 0; border-bottom: 1px solid var(--border-soft); font-size: 14px; }
.run-row:last-child { border-bottom: 0; }
.record { display: flex; align-items: center; gap: 10px; min-height: 28px; }
.record.clickable { cursor: pointer; }
.run-time { color: var(--ink); font-variant-numeric: tabular-nums; white-space: nowrap; min-width: 64px; }
.record .run-badge { min-width: 68px; justify-content: center; flex: none; }
.run-meta { color: var(--muted); font-size: 13px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; min-width: 0; }
.record .plain, .record .restricted { margin-left: auto; flex: none; }
.plain { border: 0; background: none; padding: 2px 4px; color: var(--brand-strong); font: inherit; font-size: 13.5px; cursor: pointer; }
.plain:hover { text-decoration: underline; text-underline-offset: 3px; }
.related-tables { display: flex; flex-wrap: wrap; gap: 4px 8px; }
.related-tables span { user-select: all; max-width: 100%; font-family: Consolas, "SFMono-Regular", monospace; font-size: 13px; color: #2a4034; }
.ego-detail-list { display: flex; flex-wrap: wrap; gap: 6px; }
.ego-detail-chip {
  display: inline-flex; align-items: center; gap: 5px;
  padding: 2px 9px 2px 5px; border-radius: 999px; background: #eef4f0; border: 1px solid #d7e5dc;
  color: #1f3b2c; font-size: 12.5px; line-height: 20px;
}
.task-detail-body dt, .detail-heading span, .restricted { color: var(--muted); font-size: 13px; }
.detail-heading { margin-bottom: 10px; }
.load-error { padding: 12px 16px; border: 1px solid #f2d2cc; border-radius: 10px; color: #a53c25; background: #fff6f4; font-size: 13px; overflow-wrap: anywhere; }
.empty-history { padding: 36px; text-align: center; color: var(--muted); }
@keyframes task-slide { from { transform: translateX(100%); } to { transform: none; } }
@keyframes task-return { from { transform: none; } to { transform: translateX(100%); } }
@keyframes task-fade { from { opacity: 0; } to { opacity: 1; } }
@media (max-width: 960px) { .task-drawer { width: min(572px,100vw); } }
@media (max-width: 720px) {
  .task-drawer > header, .task-detail-body { padding: 14px; }
  .task-detail-body { gap: 16px; }
  .record { flex-wrap: wrap; gap: 6px 10px; }
}
@media (max-width: 540px) {
  .task-detail-body .meta-card { grid-template-columns: 74px minmax(0,1fr); column-gap: 10px; }
}
@media (prefers-reduced-motion: reduce) {
  .task-drawer, .task-drawer.closing, .task-drawer::backdrop, .task-drawer.closing::backdrop { animation: none; }
}
@media(max-width:500px){.task-drawer footer{padding:12px}.task-drawer footer .button{padding-inline:9px}}
</style>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { request } from '../../lib/api'
import { lastUpdate, offline } from '../../lib/connection'
import { compactTime, formatDuration, formatTime, programStatusLabel, publicTableLabel, shanghaiDateKey,
  sourceLabel, tableLabel, timestampOf } from '../../lib/format'
import { useWorkspaceContext } from '../../workspace/context'
import WorkspaceIcon from '../../components/WorkspaceIcon.vue'
import TaskHostStatus from './TaskHostStatus.vue'
import TaskRunLog from './TaskRunLog.vue'
import { useToday } from '../../workspace/useToday'
import { resolutionKey } from '../../lib/today'
import IssueResolutionBanner from '../../components/IssueResolutionBanner.vue'
import { copyText, plainText, projectUrl } from '../localAutomations/watches'
import { localErrorLog, remoteLogBlocks } from '../executions/runLog.js'
import { taskDetailFields } from './taskDescription'

const props = defineProps({ initialRun:Object, task: { type: Object, required: true }, nextRun: { type: String, required: true } })
const emit = defineEmits(['close', 'view-run'])
const { handleSessionExpired, isAdmin, me, openEdit, taskIsActive, runTask, showToast } = useWorkspaceContext()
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
const visibleReason = ref('')
const logLoadError = ref(false)
watch(expanded, () => { visibleReason.value = ''; logLoadError.value = false }, { flush: 'sync' })
const recent = ref(false)
const failure = computed(() => activity.value?.failure)
const description = computed(() => taskDetailFields(props.task))
const folder = computed(() => description.value.project.split(/[\\/]+/).filter(Boolean).at(-1) || '')
const projectLink = computed(() => projectUrl(description.value.project))
const runKey = run => run.kind + ':' + run.id
const autoExpanded = ref(false)
function reasonInLog(run, message) {
  return run && expanded.value === runKey(run) && visibleReason.value.trim()
    && visibleReason.value.trim() === message?.trim()
}
const canView = run => run.kind === 'local' || isAdmin.value
const status = run => run.status === 'queued' ? '排队中' : programStatusLabel(run.status)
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
  const target = (props.initialRun && canView(props.initialRun) && list.find(r => runKey(r) === runKey(props.initialRun)))
    || list.find(canView)
  if (target) {
    expanded.value = runKey(target)
    autoExpanded.value = true
  }
}, { immediate: true })
const reason = computed(() => current.value?.hint || (failure.value && current.value?.run &&
  runKey(failure.value) === runKey(current.value.run) && failure.value.reason) || '')
const specificAdvice = computed(() => {
  const text = reason.value || ''
  if (current.value?.run?.status === 'timeout') return ['运行超时', '查看最后一条日志确认停在哪一步，再核对超时设置。']
  if (/ModuleNotFoundError|No module named/i.test(text)) return ['缺少 Python 模块', '核对模块名和任务依赖，确认执行电脑已安装所需依赖。']
  if (/PermissionError|Access is denied|拒绝访问/i.test(text)) return ['访问被拒绝', '检查运行账号权限；若在写文件，确认目标文件未被占用。']
  if (/FileNotFoundError|No such file or directory/i.test(text)) return ['找不到文件或目录', '核对日志里的路径，确认执行电脑上文件存在。']
  if (/ConnectionError|ReadTimeout|ConnectTimeout|ECONNREFUSED|连接超时/i.test(text)) return ['连接异常', '在执行电脑上检查网络和目标服务是否可用。']
  return null
})
const currentRunExpanded = computed(() => Boolean(current.value?.run && canView(current.value.run) && expanded.value === runKey(current.value.run)))
const showIssueCard = computed(() => current.value?.issue
  && (Boolean(specificAdvice.value) || logLoadError.value || (!currentRunExpanded.value && !reasonInLog(current.value.run, reason.value))))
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
async function copyFailure({ openProject = false } = {}) {
  if (copying.value || closing.value || unmounted) return
  const owner = me.value?.id
  const snapshot = {
    taskName: props.task.name,
    hostName: props.task.target_host_name || '主控部署机',
    tables: [...description.value.tables],
    run: current.value?.run ? { ...current.value.run } : null,
    canViewRun: Boolean(current.value?.run && canView(current.value.run)),
    time: current.value?.time || '',
    label: current.value?.label || '失败',
    summary: plainText(reason.value),
    url: openProject ? projectLink.value : '',
  }
  copyController?.abort()
  const activeController = copyController = new AbortController()
  const { signal } = activeController
  copying.value = true
  try {
    const result = await readFailureExcerpt(snapshot.run, snapshot.canViewRun, signal)
    if (!result.ok || signal.aborted || unmounted || closing.value || me.value?.id !== owner) return
    const text = plainText([
      '任务：' + snapshot.taskName,
      [snapshot.time && formatTime(snapshot.time), snapshot.hostName, snapshot.label].filter(Boolean).join(' · '),
      snapshot.tables.length && '数据表：' + snapshot.tables.join('、'),
      snapshot.summary && '异常：' + snapshot.summary,
      result.excerpt && '日志：\n' + result.excerpt.slice(-3500),
    ].filter(Boolean).join('\n'))
    const copied = await copyText(text)
    if (signal.aborted || unmounted || closing.value || me.value?.id !== owner) return
    if (!copied) {
      showToast('error', '复制失败，请手动复制')
      return
    }
    if (snapshot.url) {
      emit('close')
      showToast('success', result.excerpt ? '已复制异常与日志，正在打开项目' : '已复制异常信息，正在打开项目')
      window.location.href = snapshot.url
      return
    }
    copiedBadge.value = true
    clearTimeout(copiedTimer)
    copiedTimer = window.setTimeout(() => { copiedBadge.value = false }, 2200)
    showToast('success', result.excerpt ? '已复制异常与日志' : '已复制异常信息')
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
          <h3 class="task-title">{{ task.name }}</h3>
          <div class="result">
            <span class="run-badge" :class="current.run?.status || (current.issue ? 'failed' : 'neutral')">{{ today.ready ? (current.resolved ? current.rawLabel : current.label) : '—' }}</span>
            <time v-if="current.time">{{ compactTime(current.time) }}</time>
            <span class="python">Python</span>
            <span v-if="!task.enabled" class="disabled-tag">已停用</span>
          </div>
          <IssueResolutionBanner :entry="current" :name="task.name" />
          <section v-if="showIssueCard" class="issue-card" aria-label="异常详情">
            <div class="issue-card-head">
              <strong><i aria-hidden="true"></i>{{ specificAdvice ? specificAdvice[0] : '异常原因' }}</strong>
            </div>
            <p v-if="!reasonInLog(current.run, reason)" class="issue-reason">{{ reason || '未返回错误摘要，请查看下方运行日志。' }}</p>
            <p v-if="specificAdvice" class="issue-tip">建议：{{ specificAdvice[1] }}</p>
          </section>
          <dl class="meta-card">
            <dt>执行电脑</dt>
            <dd><TaskHostStatus :task="task" inline /></dd>
            <dt>关联数据表</dt>
            <dd v-if="description.tables.length" class="related-tables">
              <span v-for="table in description.tables" :key="table" :title="table">{{ description.tables.length === 1 ? tableLabel(table) : publicTableLabel(table) }}</span>
            </dd>
            <dd v-else class="meta-empty">-</dd>
            <dt>项目目录</dt>
            <dd v-if="folder && projectLink">
              <a class="meta-project-link" :href="projectLink" :title="'打开项目 · ' + description.project">
                <WorkspaceIcon name="folder" /><span>{{ folder }}</span>
              </a>
            </dd>
            <dd v-else-if="folder" :title="description.project">{{ folder }}</dd>
            <dd v-else class="meta-empty">-</dd>
          </dl>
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
                  <span class="run-meta">{{ [formatDuration(run.duration_ms), sourceLabel(run.trigger_source)].filter(v => v && v !== '—').join(' · ') }}</span>
                  <button v-if="canView(run)" type="button" class="plain" :aria-expanded="expanded === runKey(run)" @click.stop="expanded = expanded === runKey(run) ? '' : runKey(run)">
                    {{ expanded === runKey(run) ? '收起' : '查看日志' }}
                  </button>
                  <span v-else class="restricted">仅管理员</span>
                </div>
                <TaskRunLog v-if="canView(run) && expanded === runKey(run)" :run="run" @visible-reason="visibleReason = $event" @load-error="logLoadError = $event" />
              </article>
            </div>
          </section>
        </template>
      </div>
      <footer>
        <button v-if="current.issue && projectLink" type="button" class="button secondary footer-project" :disabled="copying"
          @click="copyFailure({ openProject: true })">
          <WorkspaceIcon name="folder" />{{ copying ? '准备中…' : '复制并打开' }}
        </button>
        <button v-else-if="current.issue" type="button" class="button secondary footer-project" :disabled="copying"
          @click="copyFailure()">
          {{ copiedBadge ? '已复制异常' : copying ? '复制中…' : '复制异常' }}
        </button>
        <a v-else-if="projectLink" class="button secondary footer-project" :href="projectLink" :title="description.project">
          <WorkspaceIcon name="folder" />打开项目
        </a>
        <button v-if="current.issue && current.issueRunKey" class="button secondary" :disabled="offline || resolving" @click="markResolved">{{ resolving ? '处理中…' : '标记已处理' }}</button>
        <button v-if="taskIsActive(task) && (!task.active_remote_run_id || isAdmin)" class="button primary"
          :disabled="offline" @click="launch(row => emit('view-run', row))">查看运行</button>
        <button v-else-if="!taskIsActive(task)" class="button primary" :disabled="Boolean(runDisabledReason)"
          :title="runDisabledReason || undefined" @click="launch(runTask)">{{ current.issue ? '重新运行' : '运行任务' }}</button>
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
.task-title, .detail-heading, .load-error { display: flex; align-items: center; justify-content: space-between; gap: 10px; }
.task-detail-body .task-title { font-size: 18px; font-weight: 600; letter-spacing: -0.01em; color: #142a1f; }
.task-profile .task-log { margin-top: 14px; border-radius: 10px; }
.task-profile .result { display: flex; gap: 10px; color: var(--muted); align-items: center; flex-wrap: wrap; margin: 10px 0 0; font-size: 13px; }
.python { background: #f2f4f3; color: var(--muted); border: 1px solid #e4e8e5; padding: 1px 8px; border-radius: 999px; font-size: 12px; font-weight: 500; line-height: 18px; }
.disabled-tag { background: #f2f4f3; color: var(--muted); padding: 1px 8px; border-radius: 999px; font-size: 12px; }
.issue-card {
  margin-top: 14px; padding: 13px 15px; border-radius: 12px;
  border: 1px solid #f3d6cf; border-left: 3px solid #d4523d; background: #fff8f6; color: #61261a;
  display: grid; gap: 6px; font-size: 13.5px; line-height: 1.65;
}
.issue-card-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; }
.issue-card-head strong { display: inline-flex; align-items: center; gap: 6px; color: #a83724; font-size: 13px; font-weight: 600; }
.issue-card-head strong i { width: 6px; height: 6px; border-radius: 50%; background: #d4523d; flex: none; }
.issue-reason { max-height: 132px; overflow-y: auto; white-space: pre-wrap; color: #5b251a; }
.issue-tip { padding-top: 6px; border-top: 1px dashed rgba(190, 88, 66, 0.22); color: #8c4534; font-size: 12.5px; }
.task-detail-body .meta-card {
  display: grid; grid-template-columns: 78px minmax(0, 1fr); gap: 11px 14px; margin: 14px 0 0;
  padding: 13px 16px; border-radius: 12px; background: #f7faf8; border: 1px solid #e6eee8;
  font-size: 13.5px; align-items: baseline;
}
.meta-empty { color: var(--muted); }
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
.footer-project { margin-right: auto; display: inline-flex; align-items: center; gap: 6px; text-decoration: none; color: #243b2f; }
.footer-project:hover:not(:disabled) { border-color: #b7d7c3; background: #f2faf5; color: var(--brand-strong); }
.footer-project svg { width: 15px; height: 15px; flex: none; }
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
.run-time { color: var(--ink); font-variant-numeric: tabular-nums; white-space: nowrap; }
.run-meta { color: var(--muted); font-size: 13px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; min-width: 0; }
.record .plain, .record .restricted { margin-left: auto; flex: none; }
.record .plain { border: 0; background: none; padding: 2px 4px; color: var(--brand-strong); font: inherit; font-size: 13.5px; cursor: pointer; }
.record .plain:hover { text-decoration: underline; text-underline-offset: 3px; }
.related-tables { display: flex; flex-wrap: wrap; gap: 4px 8px; }
.related-tables span { user-select: all; max-width: 100%; font-family: Consolas, "SFMono-Regular", monospace; font-size: 13px; color: #2a4034; }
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

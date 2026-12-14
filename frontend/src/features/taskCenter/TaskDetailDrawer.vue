<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { request } from '../../lib/api'
import { lastUpdate, offline } from '../../lib/connection'
import { publicTableLabel, tableLabel, formatDuration, formatTime, programStatusLabel, sourceLabel, triggerDetail } from '../../lib/format'
import { useWorkspaceContext } from '../../workspace/context'
import TaskHostStatus from './TaskHostStatus.vue'
import TaskRunLog from './TaskRunLog.vue'
import { compactTime, shanghaiDateKey, timestampOf } from '../../lib/format'
import { useToday } from '../../workspace/useToday'
import WorkspaceIcon from '../../components/WorkspaceIcon.vue'
import { copyText } from '../localAutomations/watches'
import { descriptionFields, taskDescription } from './taskDescription'

const props = defineProps({ initialRun:Object, task: { type: Object, required: true }, nextRun: { type: String, required: true } })
const emit = defineEmits(['close'])
const { handleSessionExpired, isAdmin, openEdit, taskIsActive, runTask, showToast } = useWorkspaceContext()
const dialog = ref(null)
const closing = ref(false)
const activity = ref(null)
const loading = ref(false)
const error = ref('')
const today = useToday()
const current = computed(() => today.python.get(props.task.id))
const expanded = ref('')
const recent = ref(false)
const stats = computed(() => activity.value?.stats)
const failure = computed(() => activity.value?.failure)
const description = computed(() => taskDescription(props.task.description))
const displayNote = computed(() => description.value.body.replace(
  /^([ \t]*(?:入库表|关联数据表?)(?:[^\S\n]*[:：][^\S\n]*|[^\S\n]+))(.+)$/gm,
  (_, label, names) => label + publicTableLabel(names),
))
const schedule = computed(() => props.task.trigger_type === 'cron'
  ? 'Cron · ' + (props.task.trigger_config?.expression || '保留原计划') : triggerDetail(props.task))
const runKey = run => run.kind + ':' + run.id
const canView = run => run.kind === 'local' || isAdmin.value
const status = run => run.status === 'queued' ? '排队中' : programStatusLabel(run.status)
const project = computed(() => descriptionFields(props.task.description).project)
const folder = computed(() => project.value.split(/[\\/]+/).filter(Boolean).at(-1) || '—')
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
const reason = computed(() => current.value?.hint || (failure.value && current.value?.run &&
  runKey(failure.value) === runKey(current.value.run) && failure.value.reason) || '请查看本次运行日志')
const blocked = computed(() => offline.value || taskIsActive(props.task))
function launch(action) {
  emit('close')
  action(props.task)
}
async function copyFailure() {
  const copied = await copyText([props.task.name, formatTime(current.value.time), current.value.label, reason.value].join('\n'))
  showToast(copied ? 'success' : 'error', copied ? '已复制异常信息' : '复制失败，请手动复制')
}
watch(() => today.day, () => { expanded.value = ''; recent.value = false; load() })
let previousFocus
let previousOverflow
let controller
let closeTimer
let fetchedAt = 0

async function load() {
  if (offline.value || closing.value || loading.value) return
  controller = new AbortController()
  const { signal } = controller
  loading.value = true
  try {
    const result = await request('/tasks/' + props.task.id + '/activity', { signal })
    if (signal.aborted) return
    if (!activity.value && props.initialRun && canView(props.initialRun)) expanded.value = runKey(props.initialRun)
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
  const nodes = [...dialog.value.querySelectorAll('button:not(:disabled), [tabindex="0"], summary')]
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
  load()
})
onBeforeUnmount(() => {
  controller?.abort()
  clearTimeout(closeTimer)
  dialog.value?.close()
  document.body.style.overflow = previousOverflow
  nextTick(() => { if (previousFocus?.isConnected) previousFocus.focus({ preventScroll: true }) })
})
</script>

<template>
  <Teleport to="body">
    <dialog ref="dialog" class="modal task-drawer" :class="{ closing }" aria-labelledby="task-detail-heading"
      @cancel.prevent="close" @keydown.esc.stop @keydown.tab="trapFocus" @click="backdropClick">
      <header>
        <button type="button" class="modal-close" aria-label="关闭任务详情" @click="close">×</button>
        <h2 id="task-detail-heading">任务详情</h2>
      </header>
      <div class="modal-body task-detail-body">
        <section class="task-profile" aria-label="基本信息">
          <h3 class="task-title">{{ task.name }}</h3>
          <div class="result">
            <span class="run-badge" :class="current.issue ? 'failed' : current.run?.status">{{ today.ready ? current.label : '—' }}</span>
            <time v-if="current.time">{{ compactTime(current.time) }}</time>
            <span class="python">Python</span>
          </div>
          <div class="latest-error" v-if="current.issue" role="status">{{ reason }}</div>
          <dl class="metadata">
            <dt><WorkspaceIcon name="folder"/>项目目录</dt><dd :title="project">{{ folder }}</dd>
            <dt><WorkspaceIcon name="database"/>关联数据表</dt><dd :title="description.tables.join('、')">{{ tableLabel(description.tables) || '—' }}</dd>
            <dt><WorkspaceIcon name="clock"/>定时计划</dt><dd>{{ schedule }}</dd>
            <dt><WorkspaceIcon name="calendar"/>下次运行</dt><dd>{{ nextRun }}</dd>
          </dl>
          <details>
            <summary>执行配置 <span>{{ task.target_host_name || (task.target_host_id ? '宿主机' : '主控部署机') }}　·　{{ task.enabled ? '已启用' : '已停用' }}</span></summary>
            <p v-if="description.body" class="description">{{ displayNote }}</p>
            <dl class="facts">
              <div><dt>执行程序</dt><dd>{{ task.project_entry || task.script_filename || task.app_name || '—' }}</dd></div>
              <div><dt>归属人</dt><dd>{{ task.created_by_name || '系统迁移' }}</dd></div>
              <div><dt>执行电脑</dt><dd><TaskHostStatus :task="task" inline /></dd></div>
              <div><dt>触发方式</dt><dd>{{ schedule }}</dd></div>
              <div><dt>上次执行</dt><dd>{{ formatTime(activity?.last_started_at || task.last_run_at) }}</dd></div>
              <div><dt>下次执行</dt><dd>{{ nextRun }}</dd></div>
            </dl>
            <section v-if="stats" aria-label="近 7 天运行统计">
              <div class="detail-heading"><h3>运行统计</h3><span>近 7 天 · 北京时间</span></div>
              <dl class="stats" :class="{ 'with-tables': description.tables.length }">
                <div><dt>调用次数</dt><dd>{{ stats.calls.toLocaleString() }}<small>次</small></dd></div>
                <div class="related-tables">
                  <dt>关联数据表</dt>
                  <dd v-if="description.tables.length"><span v-for="table in description.tables" :key="table" :title="table">{{ description.tables.length === 1 ? tableLabel(table) : publicTableLabel(table) }}</span></dd>
                  <dd v-else>-</dd>
                </div>
                <div title="仅统计有耗时的已结束运行"><dt>平均耗时</dt><dd>{{ formatDuration(stats.average_ms) }}</dd></div>
              </dl>
            </section>
            <section v-if="failure && !current.issue" class="latest-error" aria-label="最近异常">
              <div><strong>最近异常 · {{ status(failure) }}</strong><time>{{ formatTime(failure.recorded_at) }}</time></div>
              <p>{{ failure.reason || (canView(failure) ? '未记录具体原因' : '远程运行详情仅管理员可见') }}</p>
            </section>
          </details>
        </section>

        <div v-if="offline || error" class="load-error" role="alert">
          <span>{{ offline ? '连接中断' : error }}{{ activity ? '，当前显示上次读取的记录' : '' }}</span>
          <button v-if="!offline" type="button" class="text-button" :disabled="loading" @click="load">重试</button>
        </div>
        <p v-else-if="!activity" role="status">正在读取运行记录…</p>
        <template v-if="activity">
          <section aria-label="最近运行">
            <div class="detail-heading"><h3>{{ recent ? '最近运行记录' : '今日运行记录' }}</h3>
              <button class="text-button" @click="recent=!recent; expanded=''">{{ recent ? '返回今日' : '最近记录 〉' }}</button>
            </div>
            <p v-if="!runs.length" class="empty-history">{{ recent ? '暂无运行记录' : '今日暂无运行记录' }}</p>
            <div v-else class="history-wrap">
              <table class="task-history" aria-label="任务最近运行">
                <thead><tr><th>开始时间</th><th>状态</th><th>耗时</th><th>触发方式</th><th>日志</th></tr></thead>
                <tbody>
                  <template v-for="run in runs" :key="runKey(run)">
                    <tr class="run-row" :class="{ clickable: canView(run), opened: expanded === runKey(run) }"
                      @click="canView(run) && (expanded = expanded === runKey(run) ? '' : runKey(run))">
                      <td>{{ run.started_at ? (recent ? formatTime(run.started_at) : compactTime(run.started_at,{showToday:false})) : '未开始' }}
                        <small v-if="!run.started_at">提交于 {{ formatTime(run.recorded_at) }}</small>
                      </td>
                      <td><span class="run-result" :class="run.status"><i class="status-dot" :class="run.status"></i>{{ status(run) }}</span></td>
                      <td>{{ formatDuration(run.duration_ms) }}</td>
                      <td>{{ sourceLabel(run.trigger_source) }}</td>
                      <td>
                        <button v-if="canView(run)" type="button" class="text-button" :aria-expanded="expanded === runKey(run)">
                          {{ expanded === runKey(run) ? '收起日志' : '查看日志' }}
                        </button>
                        <span v-else class="restricted">仅管理员</span>
                      </td>
                    </tr>
                    <tr v-if="canView(run) && expanded === runKey(run)" class="log-row">
                      <td colspan="5"><TaskRunLog :run="run" /></td>
                    </tr>
                  </template>
                </tbody>
              </table>
            </div>
          </section>
        </template>
      </div>
      <footer>
        <button v-if="current.issue" class="text-button copy" @click="copyFailure">复制异常</button>
        <button class="button secondary" :disabled="blocked" @click="launch(openEdit)">编辑任务</button>
        <button class="button primary" :disabled="blocked || !task.enabled || (task.target_host_id ? !isAdmin : task.environment_status !== 'ready')"
          @click="launch(runTask)">{{ current.issue ? '重新运行' : '运行任务' }}</button>
      </footer>
    </dialog>
  </Teleport>
</template>

<style scoped>
.task-drawer {
  position: fixed; inset: 0 0 0 auto; width: min(572px, 100vw); max-width: 100vw; height: 100dvh; max-height: 100dvh;
  padding: 0; margin: 0; grid-template-rows: auto minmax(0, 1fr) auto; border: 0; border-left: 1px solid var(--border);
  border-radius: 0; box-shadow: -8px 0 32px rgba(17,24,20,.1); animation: task-slide 200ms ease-out;
}
.task-drawer:not([open]) { display: none; }
.task-drawer::backdrop { background: rgba(17,24,20,.42); animation: task-fade 200ms ease-out; }
.task-drawer.closing { pointer-events: none; animation: task-return 180ms ease-in forwards; }
.task-drawer.closing::backdrop { animation: task-fade 180ms ease-in reverse forwards; }
.task-drawer > header { align-items: center; justify-content: space-between; flex-direction:row-reverse; gap: 12px; min-height: 64px; padding: 16px 24px; }
.task-drawer h2 { font-size: 18px; }
.task-detail-body { grid-template-columns: minmax(0, 1fr); grid-auto-rows: max-content; min-height: 0; align-content: start; padding: 24px; gap: 22px; color: var(--ink); font-size: 14px; font-variant-numeric: tabular-nums; }
.task-detail-body :is(h3, p, dl, dd) { margin: 0; overflow-wrap: anywhere; }
.task-detail-body h3 { font-size: 16px; font-weight: 600; }
.task-profile, .stats, .history-wrap { border: 1px solid var(--border); border-radius: 10px; overflow: hidden; }
.task-title, .detail-heading, .latest-error > div, .load-error { display: flex; align-items: center; justify-content: space-between; gap: 10px; }
.task-detail-body .task-title {font-size:19px}
.task-profile,.history-wrap {border:none;border-radius:0}
.task-profile .result {display:flex;gap:16px;color:var(--muted);align-items:center;margin:9px 0 16px}
.python {background:#ecf3ee;padding:2px 9px;border-radius:5px;font-size:12px}
.task-detail-body .metadata {display:grid;grid-template-columns:105px 1fr;gap:14px;margin:22px 0}
.metadata dt {display:flex;align-items:center;gap:7px}
.task-detail-body .metadata dt {font-size:14px;margin:0}
.metadata svg {width:16px;height:16px}
details {border-block:1px solid var(--border-soft);padding:14px 0}
summary {cursor:pointer;color:var(--muted);font-size:13px}
summary span {float:right}
details section {margin-top:16px}
.task-drawer footer {display:flex;gap:9px;align-items:center;justify-content:flex-end;border-top:1px solid var(--border);padding:18px 24px;flex-wrap:wrap}
.copy {margin-right:auto}
.history-wrap {border-top:1px solid var(--border-soft)}
.run-row .run-result.failed,.run-row .run-result.timeout {color:var(--state-failed)}
.run-row .run-result.success {color:var(--state-success)}
.description { padding: 12px 16px; border-bottom: 1px solid var(--border-soft); color: var(--muted); white-space: pre-wrap; }
.facts, .stats { display: grid; grid-template-columns: repeat(3,minmax(0,1fr)); }
.facts > div, .stats > div { min-width: 0; padding: 12px 16px; }
.facts > div:nth-child(n+4) { border-top: 1px solid var(--border-soft); }
.facts > div:not(:nth-child(3n+1)), .stats > div + div { border-left: 1px solid var(--border-soft); }
.task-detail-body dt, .detail-heading span, .restricted { color: var(--muted); font-size: 13px; }
.task-detail-body dt { margin-bottom: 4px; }
.detail-heading { margin-bottom: 10px; }
.stats dd { font: 600 23px/1.4 "Segoe UI", "Microsoft YaHei", sans-serif; }
.stats.with-tables { grid-template-columns: minmax(0, 1fr) minmax(0, 2.5fr) minmax(0, 1fr); }
.stats.with-tables .related-tables dd { display: grid; gap: 4px; font: 500 14px/1.55 "Segoe UI", "Microsoft YaHei", sans-serif; }
.related-tables span { min-width: 0; overflow-wrap: anywhere; user-select: all; }
.stats small { margin-left: 4px; color: var(--muted); font-size: 13px; font-weight: 400; }
.latest-error, .load-error { padding: 12px 16px; border: 1px solid #f2d2cc; border-radius: 8px; color: #a53c25; background: #fff6f4; font-size: 13px; overflow-wrap: anywhere; }
.latest-error time { font-size: 12px; }
.latest-error p { margin-top: 6px; max-height: 100px; overflow-y: auto; white-space: pre-wrap; }
.task-history { font-size: 14px; table-layout: fixed; }
.task-history thead {display:none}
.task-history td { padding: 8px 2px; height: 46px; overflow-wrap: anywhere; }
.task-history th:first-child { width: 29%; }
.task-history :is(th, td):last-child:not([colspan]) { text-align: right; }
.run-row.clickable { cursor: pointer; }
.run-row td {background:transparent}
.run-row small { display: block; color: var(--muted); }
.run-result { display: inline-flex; align-items: center; gap: 6px; }
.run-row .text-button { min-height: 30px; padding: 3px 0; border: 0; background: transparent; font-size: 13px; }
.run-row .text-button:hover { text-decoration: underline; text-underline-offset: 3px; }
.log-row td { padding: 0; }
.empty-history { padding: 36px; text-align: center; color: var(--muted); }
@keyframes task-slide { from { transform: translateX(100%); } to { transform: none; } }
@keyframes task-return { from { transform: none; } to { transform: translateX(100%); } }
@keyframes task-fade { from { opacity: 0; } to { opacity: 1; } }
@media (max-width: 960px) { .task-drawer { width: min(572px,100vw); } }
@media (max-width: 720px) {
  .task-drawer > header, .task-detail-body { padding: 14px; }
  .task-detail-body { gap: 16px; }
  .facts { grid-template-columns: repeat(2,minmax(0,1fr)); }
  .facts > div, .stats > div { padding: 10px; }
  .facts > div:nth-child(n) { border-left: none; }
  .facts > div:nth-child(even) { border-left: 1px solid var(--border-soft); }
  .facts > div:nth-child(n+3) { border-top: 1px solid var(--border-soft); }
  .stats dd { font-size: 18px; }
  .task-history, .task-history th, .run-row .text-button, .restricted { font-size: 12px; }
  .task-history :is(th, td):not([colspan]) { padding: 7px 4px; }
  .task-history th:first-child { width: 31%; }
  .task-history th:last-child { width: 72px; }
  .run-result { gap: 4px; }
}
@media (max-width: 540px) {
  .stats.with-tables { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .stats.with-tables > .related-tables { grid-area: 2 / 1 / 3 / -1; border-left: 0; border-top: 1px solid var(--border-soft); }
  .task-history tr > :nth-child(4) { display: none; }
  .task-history th:first-child { width: 34%; }
}
@media (prefers-reduced-motion: reduce) {
  .task-drawer, .task-drawer.closing, .task-drawer::backdrop, .task-drawer.closing::backdrop { animation: none; }
}
.task-history {width:100%;min-width:0}
.task-history td {white-space:normal}
@media(max-width:500px){.task-drawer footer{padding:12px}.task-drawer footer .button{padding-inline:9px}}
</style>

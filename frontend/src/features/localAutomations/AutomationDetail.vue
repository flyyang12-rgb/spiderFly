<script setup>
import { ref, nextTick, onMounted, computed, onBeforeUnmount, watch } from 'vue'
import { useToday } from '../../workspace/useToday'
import { useWorkspaceContext } from '../../workspace/context'
import { resolutionKey, recoveryActive } from '../../lib/today'
import { tableLabel, compactTime } from '../../lib/format'
import { request } from '../../lib/api'
import { offline } from '../../lib/connection'
import { base, runLogs, runDay, dailyLogPage, states, plainText, planLabel } from './watches'
import WorkspaceIcon from '../../components/WorkspaceIcon.vue'
import IssueResolutionBanner from '../../components/IssueResolutionBanner.vue'
import HarnessIcon from './HarnessIcon.vue'

const props = defineProps({ row:Object, initialJob:String, copying:Boolean })
const emit = defineEmits(['close','edit','remove','open','expired'])
const drawer = ref(null), checking = ref(false), removing = ref(false)
const watchItem = computed(() => props.row.watch)
const projectName = computed(() => {
  const path = watchItem.value?.project
  if (!path) return ''
  if (/^[a-z]:[\\/]*$/i.test(path)) return path
  return path.split(/[\\/]+/).filter(Boolean).at(-1) || path
})
const personal = computed(() => watchItem.value?.origin === 'personal')
const latestMachine = computed(() => {
  if (personal.value) return '本机'
  return plainText(watchItem.value?.latest?.machine || watchItem.value?.lastMachine || runs.value.find(r => r.machine)?.machine || '')
})
const today = useToday()
const { showToast } = useWorkspaceContext()
const resolveKey = computed(() => resolutionKey(props.row.today?.issueSource, props.row.today?.issueRunKey))
const resolving = computed(() => Boolean(resolveKey.value && today.resolvingKey === resolveKey.value))
const canOffer = computed(() => watchItem.value && props.row.today.issue && props.row.today.issueRunKey && today.canLocalRerun)
const recovery = computed(() => props.row.today.recovery)
const running = computed(() => recoveryActive(recovery.value))
const confirmation = ref(''), backButton = ref(null), rerunButton = ref(null), stopButton = ref(null)
const progress = ref(null), actionError = ref(''), submitted = ref(false)
const rerunLogs = ref(null), cursor = ref(null), reading = ref(false), logsError = ref('')
let noticeTimer

watch([resolveKey, () => recovery.value?.id, () => props.row.today.issue, running], () => {
  confirmation.value = ''
  actionError.value = ''
  submitted.value = false
})
watch(() => recovery.value?.id, () => {
  rerunLogs.value = null
  logsError.value = ''
  reading.value = false
  cursor.value = null
})
async function confirmAction(action) {
  submitted.value = false
  confirmation.value = action
  actionError.value = ''
  await nextTick()
  backButton.value?.focus()
}
async function cancelAction() {
  if (removing.value) { removing.value = false; return }
  if (!confirmation.value) { emit('close'); return }
  if (today.rerunningKey) return
  const stop = confirmation.value === 'stop'
  await confirmAction('')
  const button = stop ? stopButton : rerunButton
  button.value?.focus()
}
async function submitAction() {
  const stop = confirmation.value === 'stop'
  if (!confirmation.value || offline.value || !today.canLocalRerun || today.rerunningKey) return
  if (stop ? !running.value : !canOffer.value) return
  const key = resolveKey.value
  actionError.value = ''
  try {
    const result = stop ? await today.stopIssueRecovery(recovery.value.id) : await today.startLocalYingdaoRerun({
      source: props.row.today.issueSource, runKey: props.row.today.issueRunKey,
      appUuid: watchItem.value.app_uuid, name: props.row.name,
    })
    if (!result || key !== resolveKey.value || !drawer.value) return
    confirmation.value = ''
    await nextTick()
    progress.value?.scrollIntoView({ block: 'nearest' })
    progress.value?.focus({ preventScroll: true })
    if (!stop && running.value) {
      // Native modal dialogs render above the workspace toast.
      submitted.value = true
      clearTimeout(noticeTimer)
      noticeTimer = setTimeout(() => { submitted.value = false }, 3000)
    }
  } catch (e) {
    if (key === resolveKey.value && e.status !== 401) actionError.value = e.message
  }
}
async function readRerunLogs(append = false) {
  if (reading.value) return
  if (!append && rerunLogs.value) { rerunLogs.value = null; return }
  const id = recovery.value.id
  if (!append) { rerunLogs.value = []; cursor.value = null }
  reading.value = true
  logsError.value = ''
  try {
    const data = await today.recoveryLogs(id, cursor.value || 0)
    if (!data || id !== recovery.value?.id) return
    rerunLogs.value.push(...data.logs)
    cursor.value = data.more ? data.cursor : null
  } catch (e) {
    if (id === recovery.value?.id && e.status !== 401) logsError.value = e.message
  } finally {
    if (id === recovery.value?.id) reading.value = false
  }
}
async function markResolved() {
  if (offline.value || resolving.value || !props.row.today?.issueRunKey) return
  try {
    await today.resolveIssue({
      source: props.row.today.issueSource,
      runKey: props.row.today.issueRunKey,
      name: props.row.name,
    })
    showToast('success', '已标记为今日已处理，可随时撤销')
  } catch (e) {
    if (e.status !== 401) showToast('error', e.message || '标记已处理失败')
  }
}
const logCursor = ref(0)
const runs = ref([]), nextPage = ref(1), more = ref(false), busy = ref(false), failure = ref('')
const current = ref(null), logs = ref([]), logPage = ref(1), logError = ref(''), logMore = ref(false)
let sequence = 0
async function history(reset = false) {
  if (personal.value) {
    runs.value = runDay(watchItem.value.latest) === today.day ? [watchItem.value.latest] : []
    if (current.value && current.value !== runs.value[0]?.job_uuid) {
      sequence++
      current.value = null
      logs.value = []
      checking.value = false
    }
    return
  }
  if (busy.value || !watchItem.value) return
  busy.value = true
  failure.value = ''
  const page = reset ? 1 : nextPage.value
  try {
    const result = await request(base + '/' + watchItem.value.id + '/history?page=' + page)
    const day = watchItem.value.day
    const list = result.runs.filter(run => runDay(run) === day)
    // Cloud history is ordered by start time (or trigger time), newest first.
    more.value = result.more && runDay(result.runs.at(-1)) >= day
    runs.value = reset ? list : [...runs.value, ...list]
    nextPage.value = page + 1
  } catch (e) {
    if (e.status === 401) emit('expired')
    failure.value = e.message
  } finally { busy.value = false }
}
async function readLogs(run, append = false) {
  const token = ++sequence
  if (!append && current.value === run.job_uuid) { current.value = null; checking.value = false; return }
  if (!append) { logs.value = []; logPage.value = 1; logCursor.value = 0 }
  current.value = run.job_uuid
  checking.value = true
  logError.value = ''
  logMore.value = false
  try {
    const result = await runLogs(watchItem.value.id, run.job_uuid, logPage.value, logCursor.value)
    if (token !== sequence) return
    const page = dailyLogPage(result, personal.value, today.day)
    logMore.value = page.more
    if (personal.value) logs.value.push(...page.logs)
    else logs.value.unshift(...page.logs)
    logCursor.value = result.cursor || 0
    logPage.value++
  } catch (e) {
    if (e.status === 401) emit('expired')
    if (token === sequence) logError.value = e.message
  } finally {
    if (token === sequence) checking.value = false
    if (!append) {
      await nextTick()
      if (token === sequence) drawer.value?.querySelector('article .log')?.scrollIntoView({ block: 'nearest' })
    }
  }
}
watch(() => [watchItem.value?.synced_at, watchItem.value?.latest?.job_uuid].join(), () => {
  if (nextPage.value <= 2) history(true)
})
onMounted(async () => {
  drawer.value.showModal()
  await history()
  const initial = props.initialJob && runs.value.find(run => run.job_uuid === props.initialJob)
  if (drawer.value && initial) readLogs(initial)
})
onBeforeUnmount(() => { sequence++; clearTimeout(noticeTimer); drawer.value?.close() })
</script>

<template>
  <dialog ref="drawer" class="automation-drawer" aria-labelledby="watch-title" @keydown.esc.stop @cancel.prevent="cancelAction" @click.self="e => { if (e.clientX < drawer.getBoundingClientRect().left) emit('close') }">
    <header><h2>应用详情</h2>
      <button class="modal-close" aria-label="关闭详情" autofocus @click="emit('close')">×</button></header>
    <section>
      <h2 id="watch-title"><HarnessIcon :family="row.source"/>{{ row.name }}</h2>
      <div class="result"><span class="run-badge" :class="row.today.time ? row.today.state : 'neutral'">{{ row.today.label }}</span>
        <span v-if="row.today.time && !row.today.recovered">{{ compactTime(row.today.time) }}</span>
        <span v-if="watchItem" class="trigger-tag" :class="{personal}">{{ row.triggerLabel }}</span><small v-if="row.state.provider">{{ row.state.provider }} 判定</small></div>
      <IssueResolutionBanner v-if="row.today.resolved" :entry="row.today" :name="row.name" />
      <div v-if="recovery" ref="progress" class="recovery" :class="{running, success: recovery.state === 'success'}"
        tabindex="-1" role="region" aria-label="本机重跑进展">
        <div class="progress-status" role="status">
          <strong v-if="recovery.sync_error">已提交，结果待同步：{{ recovery.sync_error }}</strong>
          <strong v-else-if="running">正在本机影刀运行…</strong>
          <strong v-else-if="recovery.state === 'success'"><WorkspaceIcon name="check"/>已在本机重跑成功</strong>
          <strong v-else>最近一次本机重跑未成功（{{ states[recovery.state] || '待确认' }}）</strong>
          <span v-if="running">{{ recovery.started_at ? '开始于' : '提交于' }} {{ compactTime(recovery.started_at || recovery.created_at, {showToday:false}) }}</span>
          <span v-else-if="recovery.ended_at">结束于 {{ compactTime(recovery.ended_at, {showToday:false}) }}</span>
        </div>
        <p v-if="!running && recovery.state !== 'success' && recovery.reason">{{ plainText(recovery.reason) }}</p>
        <div v-if="today.canLocalRerun" class="progress-actions">
          <button class="plain" :disabled="offline || reading" :aria-expanded="!!rerunLogs" @click="readRerunLogs()">{{ rerunLogs ? '收起重跑日志' : '查看重跑日志' }}</button>
          <button v-if="running" ref="stopButton" class="plain stop" :disabled="offline || !!today.rerunningKey" @click="confirmAction('stop')">停止重跑</button>
        </div>
        <p v-else>请在主控电脑查看重跑日志{{ running ? '或停止重跑' : '' }}。</p>
        <div v-if="rerunLogs && today.canLocalRerun" class="log">
          <pre v-if="rerunLogs.length || !logsError">{{ rerunLogs.map(l => [l.time, l.level, plainText(l.text)].filter(Boolean).join(' ')).join('\n') || (reading ? '正在读取…' : '暂无详细日志') }}</pre>
          <p v-if="logsError" role="alert">{{ logsError }}</p>
          <button v-if="cursor || logsError" class="plain" :disabled="reading || offline" @click="readRerunLogs(true)">{{ logsError ? '重新读取' : '更多日志' }}</button>
        </div>
      </div>
      <p v-if="row.state.hint && (!row.time || row.today.time)" class="hint" :class="{danger:row.today.issue}">{{ recovery ? '原运行异常：' : '' }}{{ row.state.hint }}</p>
      <dl v-if="watchItem" class="meta-card">
        <dt>调度机器</dt>
        <dd :class="{ 'meta-empty': !latestMachine }">{{ latestMachine || '-' }}</dd>
        <dt>关联数据表</dt>
        <dd v-if="watchItem.tables.length" :title="watchItem.tables.join('、')">{{ tableLabel(watchItem.tables) }}</dd>
        <dd v-else class="meta-empty">-</dd>
        <dt>项目目录</dt>
        <dd class="project-name" :class="{ 'meta-empty': !projectName }" :title="watchItem.project || undefined">{{ projectName || '-' }}</dd>
      </dl>
      <details v-if="watchItem && (watchItem.plans.length > 1 || watchItem.plan_error)" class="extra-plans">
        <summary>全部计划 <span>{{ watchItem.plans.length }} 条{{ row.disabled ? ' · 已停用' : '' }}</span></summary>
        <p v-for="(p,i) in watchItem.plans" :key="i">{{ planLabel(p) }}{{ p.enabled === false ? '（已停用）' : '' }}</p>
        <p v-if="watchItem.plan_error">{{ watchItem.plan_error }}</p>
      </details>
      <template v-if="watchItem">
        <h3>{{ row.multiple ? '今日应用运行记录' : '今日运行记录' }} <small v-if="row.failures && !personal">今日失败 {{ row.failures }} 次</small></h3>
        <p v-if="failure" role="alert">{{ failure }}</p>
        <p v-else-if="!runs.length">{{ busy ? '正在读取…' : '今日暂无运行记录' }}</p>
        <article v-for="run in runs" :key="run.job_uuid">
          <div class="record"><span>{{ compactTime(run.started || run.triggered,{showToday:false}) }}</span>
            <span class="run-badge" :class="run.state">{{ states[run.state] || run.label || '待确认' }}</span>
            <span v-if="run.machine && !personal" class="run-machine" title="调度机器">{{ plainText(run.machine) }}</span>
            <button class="plain" :aria-expanded="current===run.job_uuid" @click="readLogs(run)">{{ current === run.job_uuid ? '收起' : '查看日志' }}</button></div>
          <p v-if="run.reason && plainText(run.reason) !== row.state.hint">{{ plainText(run.reason) }}</p>
          <div v-if="current===run.job_uuid" class="log">
            <p v-if="logError" role="alert">{{ logError }}</p>
            <pre v-else>{{ logs.map(l => [l.time, l.level, plainText(l.text)].filter(Boolean).join(' ')).join('\n') || (checking ? '正在读取…' : '暂无详细日志') }}</pre>
            <button v-if="logMore" class="plain" :disabled="checking" @click="readLogs(run,true)">{{ personal ? '更多日志' : '更早日志' }}</button>
            <button v-if="run.state==='failed' && run.job_uuid !== watchItem.latest?.job_uuid" class="plain" :disabled="copying" @click="emit('open', row, run)">{{ row.link.url ? '复制并打开' : '复制异常' }}</button>
          </div>
        </article>
        <button v-if="more" class="plain" :disabled="busy" @click="history()">更早记录</button>
      </template>
    </section>
    <footer v-if="confirmation" class="confirm-rerun">
      <span v-if="confirmation === 'stop'">确认停止<strong>「{{ row.name }}」</strong>在本机的这次重跑？</span>
      <span v-else>将使用当前电脑的影刀客户端立即运行<strong>「{{ row.name }}」</strong><small>使用本机当前版本，无需先发版</small></span>
      <p v-if="actionError" role="alert">{{ actionError }}</p>
      <button ref="backButton" class="button secondary" :disabled="!!today.rerunningKey" @click="cancelAction">返回</button>
      <button class="button" :class="confirmation === 'stop' ? 'danger' : 'primary'"
        :disabled="offline || !today.canLocalRerun || !!today.rerunningKey" @click="submitAction">
        {{ today.rerunningKey ? '提交中…' : confirmation === 'stop' ? '确认停止重跑' : '确认在本机运行' }}
      </button>
    </footer>
    <footer v-else-if="removing"><span>确认取消关注？</span>
      <button class="button secondary" @click="removing=false">返回</button>
      <button class="button secondary danger" :disabled="offline" @click="emit('remove',watchItem)">确认移除</button>
    </footer>
    <footer v-else :class="{'issue-actions':canOffer}">
      <template v-if="watchItem">
        <button v-if="!personal" class="button danger unfollow" @click="removing=true">取消关注</button>
        <button class="button secondary" @click="emit('edit',watchItem)">{{ personal ? '关联项目' : '编辑关注' }}</button>
      </template>
      <button v-if="watchItem && row.today.issue" class="button copy" :class="canOffer ? 'secondary' : 'primary'" :disabled="copying" @click="emit('open',row)">{{ row.link.url ? '复制并打开' : '复制异常' }}</button>
      <button v-if="row.today.issue && row.today.issueRunKey" class="button secondary" :disabled="offline || resolving || !!today.rerunningKey" @click="markResolved">{{ resolving ? '处理中…' : '标记已处理' }}</button>
      <button v-if="canOffer" ref="rerunButton" class="button primary"
        :disabled="offline || resolving || !!today.rerunningKey"
        @click="confirmAction('start')">一键重跑</button>
      <a v-if="row.link.url && !(watchItem && row.today.issue)" class="button primary" :href="row.link.url" :target="row.link.external ? '_blank' : undefined" rel="noopener noreferrer">打开项目</a>
    </footer>
    <div v-if="submitted" class="toast rerun-toast" role="status"><span class="toast-icon">✓</span>已提交到本机影刀运行</div>
  </dialog>
</template>

<style scoped>
.automation-drawer{position:fixed;inset:0 0 0 auto;margin:0;padding:0;width:min(572px,100vw);height:100dvh;max-width:100%;max-height:100dvh;border:0;color:var(--text);box-shadow:-8px 0 32px #1935220f;overflow:hidden}
.automation-drawer[open]{display:grid;grid-template-rows:auto 1fr auto;grid-template-columns:minmax(0,1fr)}
.automation-drawer::backdrop{background:#142c2040}
header, footer,.result,.record{display:flex;gap:12px;align-items:center}
header,footer{padding:18px 24px;border-bottom:1px solid var(--border)}
footer{border-top:1px solid var(--border);justify-content:flex-end;flex-wrap:wrap;gap:8px}
footer .unfollow{margin-right:auto;background:transparent;border-color:transparent;color:var(--muted);padding-inline:4px}
footer .unfollow:hover:not(:disabled){background:var(--coral-soft);border-color:transparent;color:var(--state-failed)}
footer .danger:not(.unfollow):hover:not(:disabled){background:var(--coral-soft);border-color:#dc9686}
.project-name{display:block;overflow-wrap:anywhere}
section{padding:20px 24px;min-height:0;overflow:auto;overflow-wrap:anywhere}
h2{flex:1;font-size:var(--workspace-item-title);margin:0;overflow-wrap:anywhere}
h3{font-size:15px;margin:20px 0 10px}
h3 small{color:#b13828;margin-left:8px;font-weight:400}
dl.meta-card{display:grid;grid-template-columns:80px 1fr;gap:10px 14px;font-size:13.5px;margin:16px 0 0;padding:12px 14px;border-radius:10px;background:var(--surface-subtle);border:1px solid var(--border-soft);align-items:baseline}
.meta-empty{color:var(--muted)}
.extra-plans{border-block:1px solid var(--border-soft);padding:12px 0;margin-top:14px;color:var(--muted);font-size:13px}
dt,small,.result,p{color:var(--muted)}
dd{margin:0;min-width:0}
p{font-size:14px;white-space:pre-wrap;margin:8px 0 0}
.hint{background:var(--surface-subtle);padding:12px;border-radius:8px;color:var(--ink)}
article{border-top:1px solid var(--border-soft);padding:13px 0;font-size:14px}
.plain{color:var(--brand-strong);border:none;background:none;padding:2px;cursor:pointer;font-size:14px}
.record button{margin-left:auto}
.run-machine{color:var(--muted);font-size:12.5px}
.log{margin-top:10px;padding:12px;background:var(--surface-subtle);font-size:13px;border-radius:8px}
.log button{margin:6px 10px 0 0}
pre{max-height:280px;overflow:auto;white-space:pre-wrap;word-break:break-word;font:13px/1.7 Consolas,monospace}
a{text-decoration:none}
@media(max-width:500px){header,footer,section{padding:14px}footer .button{padding-inline:8px}.record{gap:6px;flex-wrap:wrap}}
#watch-title {display:flex;align-items:center;gap:7px;font-size:18px;margin-bottom:8px}
.result {font-size:13.5px;flex-wrap:wrap}
.hint.danger {color:#ae3926;background:#fff4ef;border:1px solid #ffd6c8;margin-top:14px}
summary {cursor:pointer}
summary span {float:right}
.log {padding:0;background:none}
.log pre {padding:14px;background:#17231c;color:#eff9f1;border-radius:9px}
.issue-actions .button {padding-inline:10px;font-size:14px}
.confirm-rerun {background:var(--surface-subtle);font-size:14px;line-height:1.65;max-height:50dvh;overflow:auto}
.confirm-rerun>span,.confirm-rerun p {width:100%;overflow-wrap:anywhere}
.confirm-rerun strong {display:inline-block;max-width:100%;vertical-align:top}
.confirm-rerun small {display:block;font-size:13px;margin-top:2px}
.confirm-rerun p,.recovery [role=alert] {color:var(--state-failed);margin:0}
.recovery {margin-top:14px;padding:12px 14px;border-radius:8px;border:1px solid var(--border);background:var(--surface-subtle);font-size:13px}
.recovery.running {background:#f2f7fd;border-color:#d5e5f6;color:var(--state-running)}
.recovery.success {background:#f2faf5;border-color:#cce6d5;color:#195838}
.progress-status,.progress-actions,.progress-status strong {display:flex;align-items:center;flex-wrap:wrap;gap:5px 14px}
.progress-status {justify-content:space-between}
.progress-status strong {font-weight:600;gap:6px}
.progress-status svg {height:15px;width:15px}
.progress-status span {font-size:12px;color:var(--muted)}
.progress-actions {margin-top:7px}
.progress-actions button {font-size:13px;min-height:25px;padding:0}
.progress-actions button:enabled:hover {text-decoration:underline}
.progress-actions .stop {color:var(--muted)}
.recovery pre {margin:0}
.rerun-toast {position:absolute;top:8px;bottom:auto;left:50%;right:auto;translate:-50% 0;min-width:0;width:max-content;padding:7px 12px;font-size:14px;pointer-events:none}
@media(max-width:534px){
  .rerun-toast {left:auto;right:49px;translate:none}
  .issue-actions {display:grid;grid-template-columns:repeat(3,minmax(0,1fr))}
  .issue-actions .button {padding-inline:4px}
  .issue-actions .unfollow {grid-column:1/3}
  .issue-actions .copy {grid-column:1}
  .issue-actions .button:has(+ .copy) {grid-column:3}
}
@media(max-width:355px){
  .automation-drawer:has(.rerun-toast) header h2 {visibility:hidden}
}
</style>

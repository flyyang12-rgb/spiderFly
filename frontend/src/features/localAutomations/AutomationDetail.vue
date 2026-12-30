<script setup>
import { useLocalT3 } from '../../lib/localT3'
import { ref, nextTick, onMounted, computed, onBeforeUnmount, watch } from 'vue'
import { useToday } from '../../workspace/useToday'
import { useWorkspaceContext } from '../../workspace/context'
import FailureAdvice from '../executions/FailureAdvice.vue'
import RepairObservation from './RepairObservation.vue'
import { watchBrief, briefText } from './watchBrief'
import { resolutionKey, recoveryActive, failureText } from '../../lib/today'
import { tableLabel, compactTime } from '../../lib/format'
import { request } from '../../lib/api'
import { offline } from '../../lib/connection'
import { base, runLogs, runDay, dailyLogPage, isLogError, states, plainText, planLabel, maintenanceNote, maintenanceBadge, maintenanceRows } from './watches'
import WorkspaceIcon from '../../components/WorkspaceIcon.vue'
import IssueResolutionBanner from '../../components/IssueResolutionBanner.vue'
import HarnessIcon from './HarnessIcon.vue'

const props = defineProps({ row:Object, initialJob:String, copying:Boolean })
const emit = defineEmits(['close','edit','remove','open','expired','refresh'])
const drawer = ref(null), checking = ref(false), removing = ref(false), closing = ref(false)
let closeTimer
let unmounted = false
function closeDrawer() {
  if (closing.value) return
  historySeq++
  sequence++
  historyController?.abort()
  logController?.abort()
  if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
    emit('close')
    return
  }
  closing.value = true
  closeTimer = window.setTimeout(() => emit('close'), 180)
}
function formatLogClock(value) {
  const text = String(value || '').trim()
  if (!text) return ''
  const clock = text.match(/(\d{2}:\d{2}:\d{2})/)
  if (Number.isFinite(Date.parse(text)) && /(?:T|Z|[+-]\d{2}:?\d{2})$/i.test(text)) {
    return compactTime(text, { showToday: false })
  }
  return clock ? clock[1] : text
}
const watchItem = computed(() => props.row.watch)
const projectName = computed(() => {
  const path = watchItem.value?.project
  if (!path) return ''
  if (/^[a-z]:[\\/]*$/i.test(path)) return path
  return path.split(/[\\/]+/).filter(Boolean).at(-1) || path
})
const personal = computed(() => watchItem.value?.origin === 'personal')
const today = useToday()
const { showToast } = useWorkspaceContext()
const { ready, openProject, debugLabel } = useLocalT3(showToast)
const failureLabel = computed(() => ready(watchItem.value?.project) ? debugLabel(props.copying) :
  props.row.link.url ? '复制并打开' : '复制异常')
const resolveKey = computed(() => resolutionKey(props.row.today?.issueSource, props.row.today?.issueRunKey))
const resolving = computed(() => Boolean(resolveKey.value && today.resolvingKey === resolveKey.value))
const inMaintenance = computed(() => !!watchItem.value?.latest?.maintenance?.busy)
const initialAnalysis = computed(() => failureText(watchItem.value?.latest, props.row.state.hint))
const brief = computed(() => {
  const run = watchItem.value?.latest
  return watchBrief(initialAnalysis.value, run?.failure_detail, run?.reason)
})
const handled = computed(() => !!(props.row.today.recovered || props.row.today.resolved))
const canConfigure = computed(() => watchItem.value?.can_maintain && !personal.value)
const recovery = computed(() => props.row.today.recovery)
const running = computed(() => recoveryActive(recovery.value))
const canOffer = computed(() => !inMaintenance.value && watchItem.value && props.row.today.issue && props.row.today.issueRunKey && today.canLocalRerun)
const activeMaintenance = computed(() => {
  const latest = watchItem.value?.latest
  const repair = latest?.maintenance
  if (latest?.maintenance_succeeded && !repair) return { label: '维护成功' }
  if (handled.value && !repair?.busy && repair?.label !== '维护成功') return null
  return repair
})
const showRetry = computed(() => !!recovery.value && !props.row.today.resolved &&
  (!!props.row.today.retryLabel || !inMaintenance.value))
const statusLabel = computed(() => showRetry.value ? props.row.today.retryLabel : activeMaintenance.value?.label)
const badge = computed(() => maintenanceBadge(statusLabel.value))
const repairNote = computed(() => showRetry.value ? '' : maintenanceNote(initialAnalysis.value, activeMaintenance.value))
const historyOpen = ref(true)
let logChosen = false
const retryTime = computed(() => recovery.value?.started_at || recovery.value?.created_at || recovery.value?.ended_at)
const confirmation = ref(''), backButton = ref(null), rerunButton = ref(null), stopButton = ref(null)
const actionError = ref(''), submitted = ref(false)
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
  if (!confirmation.value) { closeDrawer(); return }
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
    const target = drawer.value?.querySelector('.maintenance-switch .status-toggle') || drawer.value
    target?.focus({ preventScroll: true })
    target?.scrollIntoView({ block: 'nearest' })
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
const rerunEnd = ref(null)
watch(rerunEnd, (end, _, cleanup) => {
  if (!end) return
  const observer = new IntersectionObserver(([entry]) => {
    if (entry.isIntersecting && end === rerunEnd.value && !closing.value && !unmounted) readRerunLogs(true)
  }, { root: end.parentElement })
  observer.observe(end)
  cleanup(() => observer.disconnect())
}, { flush: 'post' })

async function readRerunLogs(append = false) {
  if (reading.value) return
  logChosen = true
  if (!append && rerunLogs.value) { rerunLogs.value = null; return }
  const id = recovery.value.id
  if (!append) { rerunLogs.value = []; cursor.value = null }
  reading.value = true
  logsError.value = ''
  try {
    const data = await today.recoveryLogs(id, cursor.value || 0)
    if (!data || id !== recovery.value?.id) return
    rerunLogs.value.push(...data.logs)
    cursor.value = data.more && data.cursor > (cursor.value || 0) ? data.cursor : null
  } catch (e) {
    if (id === recovery.value?.id && e.status !== 401) logsError.value = e.message
  } finally {
    if (id === recovery.value?.id) reading.value = false
  }
}
async function markResolved() {
  if (offline.value || resolving.value || !props.row.today?.issueRunKey) return
  try {
    const saved = await today.resolveIssue({
      source: props.row.today.issueSource,
      runKey: props.row.today.issueRunKey,
      name: props.row.name,
    })
    if (!saved) return
    showToast('success', '已标记为今日已处理，可随时撤销')
  } catch (e) {
    if (e.status !== 401) showToast('error', e.message || '标记已处理失败')
  }
}
const logCursor = ref(0)
const runs = ref([]), nextPage = ref(1), more = ref(false), busy = ref(false), failure = ref('')
const current = ref(null), logs = ref([]), logPage = ref(1), logError = ref(''), logMore = ref(false)
const activeRun = computed(() => runs.value.find(r => r.job_uuid === current.value))
const repaired = run => run?.maintenance?.label === '维护成功' || run?.maintenance_succeeded
// One debug action for the selected historical failure, otherwise for the current issue.
const debugRun = computed(() => {
  const run = activeRun.value
  if (historyOpen.value && run && run.job_uuid !== watchItem.value?.latest?.job_uuid && !repaired(run) &&
      (run.state === 'failed' || (run.state !== 'success' && logs.value.some(isLogError)))) return run
  return null
})
const showFailure = computed(() => !!(debugRun.value || (watchItem.value && props.row.today.issue && !repaired(watchItem.value.latest))))
function openFailure() {
  if (debugRun.value) emit('open', props.row, debugRun.value, logs.value)
  else emit('open', props.row)
}
const runItems = computed(() => maintenanceRows(runs.value, current.value))
let sequence = 0
let historySeq = 0
let historyController = null
let logController = null
async function history(reset = false) {
  if (personal.value) {
    runs.value = runDay(watchItem.value.latest) === today.day ? [watchItem.value.latest] : []
    if (current.value && current.value !== runs.value[0]?.job_uuid) {
      sequence++
      logController?.abort()
      current.value = null
      logs.value = []
      checking.value = false
    }
    return
  }
  if (!watchItem.value || unmounted || closing.value) return
  if (busy.value && !reset) return
  historyController?.abort()
  const controller = historyController = new AbortController()
  const seq = ++historySeq
  busy.value = true
  failure.value = ''
  const page = reset ? 1 : nextPage.value
  try {
    const result = await request(base + '/' + watchItem.value.id + '/history?page=' + page, { signal: controller.signal })
    if (unmounted || closing.value || seq !== historySeq || controller.signal.aborted) return
    const day = watchItem.value.day
    const list = result.runs.filter(run => runDay(run) === day)
    // Cloud history is ordered by start time (or trigger time), newest first.
    more.value = result.more && runDay(result.runs.at(-1)) >= day
    runs.value = reset ? list : [...runs.value, ...list]
    nextPage.value = page + 1
  } catch (e) {
    if (unmounted || closing.value || seq !== historySeq || controller.signal.aborted) return
    if (e.status === 401) emit('expired')
    failure.value = e.message
  } finally {
    if (seq === historySeq && historyController === controller) {
      historyController = null
      busy.value = false
    }
  }
}
async function readLogs(run, mode = 'open') {
  logChosen = true
  logController?.abort()
  const token = ++sequence
  if (mode === 'open' && current.value === run.job_uuid) { current.value = null; checking.value = false; return }
  if (unmounted || closing.value) return
  if (mode === 'open' || mode === 'initial') { logs.value = []; logPage.value = 1; logCursor.value = 0 }
  const controller = logController = new AbortController()
  current.value = run.job_uuid
  checking.value = true
  logError.value = ''
  logMore.value = false
  try {
    const pageNumber = mode === 'refresh' ? 1 : logPage.value
    const result = await runLogs(watchItem.value.id, run.job_uuid, pageNumber, logCursor.value, { signal: controller.signal })
    if (unmounted || closing.value || token !== sequence || controller.signal.aborted) return
    if (result.scoped && result.started !== (run.started || run.triggered)) {
      logError.value = '运行已更新，正在刷新日志'
      emit('refresh')
      return
    }
    const page = dailyLogPage(result, personal.value, today.day)
    logMore.value = page.more
    if (mode === 'refresh') logs.value = page.logs
    else if (personal.value) logs.value.push(...page.logs)
    else logs.value.unshift(...page.logs)
    logCursor.value = result.cursor || 0
    logPage.value = pageNumber + 1
  } catch (e) {
    if (unmounted || closing.value || token !== sequence || controller.signal.aborted) return
    if (e.status === 401) emit('expired')
    logError.value = e.message
  } finally {
    if (token === sequence && logController === controller) {
      logController = null
      checking.value = false
    }
    if (mode === 'open') {
      await nextTick()
      if (historyOpen.value && !unmounted && !closing.value && token === sequence) drawer.value?.querySelector('article .log')?.scrollIntoView({ block: 'nearest' })
    }
  }
}
const attempt = run => JSON.stringify([run?.job_uuid, run?.started || run?.triggered, run?.ended, run?.state])
const latestRun = computed(() => runs.value.find(run => attempt(run) === attempt(watchItem.value?.latest)))
const latestReceipt = computed(() => {
  if (badge.value?.tone !== 'success' || showRetry.value) return null
  const repair = latestRun.value?.maintenance
  return repair?.label === '维护成功' ? repair : activeMaintenance.value
})
const showHistorySummary = run => !latestReceipt.value ||
  (run.maintenance?.original || run.job_uuid) !== (latestReceipt.value.original || watchItem.value.latest.job_uuid)
const summaryRows = computed(() => {
  const tone = badge.value?.tone
  if (showRetry.value) {
    const retry = recovery.value
    if (retry.sync_error) return [['同步', '已提交，结果待同步：' + retry.sync_error]]
    if (running.value) {
      const start = retryTime.value
      return [['当前进度', (retry.started_at ? '正在本机重跑' : '已提交到本机影刀') +
        (start ? ' · ' + compactTime(start, { showToday: false }) : '')]]
    }
    if (tone === 'success') return [
      ['原因', briefText(brief.value)], ['处理', '本机重跑'], ['验证', '运行成功'],
    ]
    return [[tone === 'failed' ? '失败原因' : '重跑状态',
      retry.reason ? briefText(watchBrief(failureText(retry), null, retry.reason)) : '本机重跑' + (states[retry.state] || '待确认')]]
  }
  if (tone === 'success') {
    if (!canConfigure.value && !latestReceipt.value?.summary) return [['验证', '本次异常已处理。']]
    const receipt = latestReceipt.value?.summary
    if (!receipt) return [['处理', failure.value || (busy.value ? '正在读取维护摘要…' : '暂无维护摘要')]]
    return [['原因', briefText(watchBrief(receipt.cause))], ['处理', receipt.fix], ['验证', receipt.verification]]
      .filter(([, value]) => value)
  }
  if (tone === 'failed') return [['失败原因', repairNote.value || '未记录其他失败原因']]
  if (tone === 'running') return [['当前进度', {
    '等待排错': '已排队，等待排查', 'T3 排错中': '正在排查报错原因', '待核验': '正在核对维护结果',
  }[statusLabel.value] || '正在处理']]
  return []
})
// Open one log per drawer. A refresh must not undo a manual collapse or switch.
const requestedJob = computed(() => props.initialJob || (props.row.multiple ? props.row.today.job : ''))
watch([runs, historyOpen], ([list, open]) => {
  if (!open || logChosen || !watchItem.value || unmounted || closing.value) return
  if (!props.initialJob && recovery.value && today.canLocalRerun && !offline.value) {
    readRerunLogs()
    return
  }
  const target = requestedJob.value
    ? list.find(run => run.job_uuid === requestedJob.value)
    : !props.row.multiple && list[0]
  if (target) readLogs(target, props.initialJob ? 'open' : 'initial')
})
watch([() => watchItem.value?.synced_at, () => watchItem.value?.latest], async ([sync, run], [lastSync, previous]) => {
  const changed = attempt(run) !== attempt(previous)
  const finished = run?.maintenance?.label !== previous?.maintenance?.label &&
    ['维护成功', '失败'].includes(run?.maintenance?.label)
  const follow = changed && current.value && current.value === previous?.job_uuid
  if (follow) {
    sequence++
    logController?.abort()
    current.value = null
    checking.value = false
    logs.value = []
    runs.value = []
  }
  if (changed || ((finished || sync !== lastSync) && nextPage.value <= 2)) await history(true)
  // A receipt can arrive after the console finished syncing. Keep an older log or extra pages open.
  if (finished && !changed && !checking.value && logPage.value <= 2 && current.value === run.job_uuid &&
      attempt(activeRun.value) === attempt(run)) {
    readLogs(run, 'refresh')
  }
  if (follow && run && !current.value && attempt(run) === attempt(watchItem.value?.latest)) {
    const latest = runs.value.find(item => attempt(item) === attempt(run))
    if (latest) readLogs(latest, 'initial')
  }
})
onMounted(async () => {
  drawer.value.showModal()
  drawer.value.focus({ preventScroll: true })
  await history()
  if (unmounted || closing.value || !drawer.value) return
  // A notification or a particular plan can point past the first page.
  const wantedJob = requestedJob.value
  if (!wantedJob) return
  const found = () => runs.value.some(run => run.job_uuid === wantedJob)
  for (let extra = 0; !found() && more.value && !failure.value && extra < 5; extra++) {
    await history()
    if (unmounted || closing.value || !drawer.value) return
  }
  if (props.initialJob && !found() && !failure.value) failure.value = '这次运行已更新或不在当前记录中，请查看最新状态'
})
onBeforeUnmount(() => {
  unmounted = true
  sequence++
  historySeq++
  historyController?.abort()
  logController?.abort()
  clearTimeout(noticeTimer)
  clearTimeout(closeTimer)
  drawer.value?.close()
})
</script>

<template>
  <dialog ref="drawer" class="automation-drawer" :class="{ closing }" tabindex="-1" aria-labelledby="watch-title" @keydown.esc.stop @cancel.prevent="cancelAction" @click.self="e => { if (e.clientX < drawer.getBoundingClientRect().left) closeDrawer() }">
    <header>
      <h2>应用详情</h2>
      <div class="drawer-header-actions">
        <button v-if="watchItem" type="button" class="header-edit-btn" @click="emit('edit',watchItem)">{{ personal ? '关联项目' : '编辑关注' }}</button>
        <span v-if="watchItem" class="header-divider" aria-hidden="true"></span>
        <button class="modal-close" aria-label="关闭详情" @click="closeDrawer">×</button>
      </div>
    </header>
    <section class="drawer-body">
      <div class="title-row">
        <h2 id="watch-title"><HarnessIcon :family="row.source"/><span>{{ row.name }}</span></h2>
        <span v-if="watchItem" class="source-pill">{{ row.triggerLabel }}</span>
        <small v-if="row.state.provider" class="provider-note">{{ row.state.provider }} 判定</small>
      </div>
      <dl v-if="watchItem" class="meta-card">
        <dt>调度机器</dt>
        <dd :class="{ 'meta-empty': !row.machine }">{{ row.machine || '—' }}</dd>
        <dt>日志来源</dt>
        <dd>{{ personal ? '当前电脑的影刀客户端' : '影刀控制台' }}<template v-if="watchItem.synced_at"> · {{ compactTime(watchItem.synced_at, { showToday: false }) }} 同步</template></dd>
        <dt>关联数据表</dt>
        <dd v-if="watchItem.tables.length > 3" class="related-tables">
          <details :key="watchItem.app_uuid">
            <summary>共 {{ watchItem.tables.length }} 张表</summary>
            <div v-for="table in watchItem.tables" :key="table" :title="table">{{ tableLabel(table) }}</div>
          </details>
        </dd>
        <dd v-else-if="watchItem.tables.length" class="related-tables" :title="watchItem.tables.join('、')">{{ tableLabel(watchItem.tables) }}</dd>
        <dd v-else class="meta-empty">-</dd>
        <dt>项目目录</dt>
        <dd v-if="projectName && row.link.url" class="project-name">
          <a class="meta-project-link" :href="row.link.url" @click="openProject($event, row.watch?.project)" :target="row.link.external ? '_blank' : undefined" rel="noopener noreferrer" :title="'打开项目 · ' + watchItem.project">
            <WorkspaceIcon name="folder" /><span>{{ projectName }}</span>
          </a>
        </dd>
        <dd v-else class="project-name" :class="{ 'meta-empty': !projectName }" :title="watchItem.project || undefined">{{ projectName || '-' }}</dd>
      </dl>
      <details v-if="watchItem && (watchItem.plans.length > 1 || watchItem.plan_error)" class="extra-plans">
        <summary>全部计划 <span>{{ watchItem.plans.length }} 条{{ row.disabled ? ' · 已停用' : '' }}</span></summary>
        <p v-for="(p,i) in watchItem.plans" :key="i">{{ planLabel(p) }}{{ p.enabled === false ? '（已停用）' : '' }}</p>
        <p v-if="watchItem.plan_error">{{ watchItem.plan_error }}</p>
      </details>
      <IssueResolutionBanner :entry="row.today" :name="row.name" />
      <FailureAdvice v-if="watchItem && row.today.issue" :reason="initialAnalysis"
        :brief="brief" :pending="watchItem.latest?.failure_pending" />
      <p v-else-if="!badge && row.state.hint && (!row.time || row.today.time) && (!watchItem || !row.today.issueRunKey || row.state.kind !== 'failed')"
        class="hint" :class="{danger:row.today.issue}">{{ row.state.hint }}</p>
      <RepairObservation v-if="canConfigure || showRetry || badge" watch-layout
        :endpoint="canConfigure ? base + '/' + watchItem.id + '/maintenance' : undefined"
        :key="attempt(watchItem.latest) + ':' + (recovery?.id || '')" :note="!badge || badge.tone === 'running' ? repairNote : ''"
        :enabled="watchItem.maintenance_enabled" :revision="watchItem.revision" :label="statusLabel"
        @refresh="emit('refresh')" @expired="emit('expired')">
        <template v-if="badge || showRetry" #details>
          <div class="maintenance-detail" :class="badge?.tone" role="region"
            :aria-label="showRetry ? '本机重跑进展' : '维护摘要'">
            <dl class="detail-rows">
              <template v-for="[key, value] in summaryRows" :key="key">
                <dt>{{ key }}</dt><dd>{{ value }}</dd>
              </template>
            </dl>
            <button v-if="inMaintenance && badge && activeMaintenance?.has_thread && showFailure && !debugRun"
              class="plain progress-debug" :disabled="copying" @click="emit('open', props.row, watchItem.latest, null, true)">{{ failureLabel }}</button>
          </div>
        </template>
      </RepairObservation>
      <template v-if="watchItem">
        <h3 class="section-heading">
          <button type="button" :aria-expanded="historyOpen" aria-controls="today-records" @click="historyOpen = !historyOpen">
            {{ row.multiple ? '今日应用运行记录' : '今日运行记录' }}
          </button>
        </h3>
        <div id="today-records" v-show="historyOpen">
          <div v-if="recovery" class="retry-record">
            <div class="record">
              <span v-if="retryTime" class="run-time">{{ compactTime(retryTime, {showToday:false}) }}</span>
              <span class="run-badge" :class="running ? 'running' : recovery.state">{{ states[recovery.state] || '待确认' }}</span>
              <span class="run-machine">本机重跑</span>
              <button v-if="today.canLocalRerun" class="plain" :disabled="offline || reading"
                :aria-expanded="!!rerunLogs" @click="readRerunLogs()">{{ rerunLogs ? '收起' : '查看日志' }}</button>
              <span v-else class="run-machine">请在主控电脑查看日志</span>
            </div>
            <div v-if="rerunLogs && today.canLocalRerun" class="log">
              <div v-if="rerunLogs.length || !logsError" class="log-box" tabindex="0">
                <template v-if="rerunLogs.length">
                  <div v-for="(l, i) in rerunLogs" :key="i" class="log-line" :class="{ 'is-error': isLogError(l) }">
                    <span v-if="formatLogClock(l.time)" class="log-time">{{ formatLogClock(l.time) }}</span>
                    <span v-if="l.level" class="log-level">{{ l.level }}</span>
                    <span class="log-msg">{{ plainText(l.text) }}</span>
                  </div>
                </template>
                <div v-else class="log-muted">{{ reading ? '正在读取…' : '暂无详细日志' }}</div>
                <div v-if="cursor && historyOpen && !reading && !logsError && !offline" :key="cursor" ref="rerunEnd" aria-hidden="true"></div>
              </div>
              <p v-if="logsError" role="alert">{{ logsError }}</p>
              <button v-if="logsError" class="plain" :disabled="reading || offline" @click="readRerunLogs(true)">重新读取</button>
            </div>
          </div>
          <p v-if="failure" class="drawer-msg" role="alert">{{ failure }}</p>
          <p v-else-if="!runs.length && !recovery" class="drawer-msg">{{ busy ? '正在读取…' : '今日暂无运行记录' }}</p>
          <article v-for="{ run, summary } in runItems" :key="run.job_uuid">
            <div class="record"><span class="run-time">{{ compactTime(run.started || run.triggered,{showToday:false}) }}</span>
              <span class="run-badge" :class="run.state">{{ states[run.state] || run.label || '待确认' }}</span>
              <span v-if="run.machine && !personal" class="run-machine" title="实际执行机器">{{ plainText(run.machine) }}</span>
              <button class="plain" :aria-expanded="current===run.job_uuid" @click="readLogs(run)">{{ current === run.job_uuid ? '收起' : '查看日志' }}</button></div>
            <p v-if="run.reason && run.job_uuid !== watchItem.latest?.job_uuid" class="run-reason">{{ run.state === 'failed' ? failureText(run) : plainText(run.reason) }}</p>
            <div v-if="current===run.job_uuid" class="log">
              <p v-if="logError" role="alert">{{ logError }}</p>
              <div v-else class="log-box" tabindex="0">
                <template v-if="logs.length">
                  <div v-for="(l, i) in logs" :key="i" class="log-line" :class="{ 'is-error': isLogError(l) }">
                    <span v-if="formatLogClock(l.time)" class="log-time">{{ formatLogClock(l.time) }}</span>
                    <span v-if="l.level" class="log-level">{{ l.level }}</span>
                    <span class="log-msg">{{ plainText(l.text) }}</span>
                  </div>
                </template>
                <div v-else class="log-muted">{{ checking ? '正在读取…' : '暂无详细日志' }}</div>
              </div>
              <div v-if="logMore" class="log-actions">
                <button class="plain" :disabled="checking" @click="readLogs(run,'more')">{{ personal ? '更多日志' : '更早日志' }}</button>
              </div>
            </div>
            <div v-if="summary && showHistorySummary(run)" class="maintenance-card" role="region" aria-label="自动维护结果">
              <div class="maintenance-card-head">
                <span class="maintenance-card-check" aria-hidden="true"><WorkspaceIcon name="check" /></span>
                <strong>维护摘要</strong>
                <span v-if="summary.elapsed" class="maintenance-card-elapsed">耗时 {{ summary.elapsed }}</span>
              </div>
              <dl v-if="summary.cause || summary.fix || summary.verification" class="maintenance-card-rows">
                <template v-if="summary.cause">
                  <dt>原因</dt>
                  <dd>{{ summary.cause }}</dd>
                </template>
                <template v-if="summary.fix">
                  <dt>修复</dt>
                  <dd>{{ summary.fix }}</dd>
                </template>
                <template v-if="summary.verification">
                  <dt>验证</dt>
                  <dd>{{ summary.verification }}</dd>
                </template>
              </dl>
            </div>
          </article>
          <button v-if="more" class="plain" :disabled="busy" @click="history()">更早记录</button>
        </div>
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
      <button v-if="watchItem && !personal" class="button danger unfollow" @click="removing=true">取消关注</button>
      <button v-if="running && today.canLocalRerun" ref="stopButton" class="button secondary" :disabled="offline || !!today.rerunningKey"
        @click="confirmAction('stop')">停止重跑</button>
      <button v-if="row.today.issue && row.today.issueRunKey && !inMaintenance && !debugRun" class="button secondary"
        :disabled="offline || resolving || !!today.rerunningKey" @click="markResolved">{{ resolving ? '处理中…' : '标记已处理' }}</button>
      <button v-if="canOffer && !debugRun" ref="rerunButton" class="button" :class="showFailure ? 'secondary' : 'primary'"
        :disabled="offline || resolving || !!today.rerunningKey"
        @click="confirmAction('start')">重新运行</button>
      <button v-if="showFailure && (!inMaintenance || !badge || debugRun)" class="button copy primary footer-icon-btn"
        :disabled="copying || (inMaintenance && !!debugRun)" @click="openFailure">
        <WorkspaceIcon v-if="row.link.url" name="folder" />{{ failureLabel }}
      </button>
      <a v-if="row.link.url && !showFailure && !running" class="button primary footer-icon-btn" :href="row.link.url" @click="openProject($event, row.watch?.project)" :target="row.link.external ? '_blank' : undefined" rel="noopener noreferrer">
        <WorkspaceIcon name="folder" />打开项目
      </a>
    </footer>
    <div v-if="submitted" class="toast rerun-toast" role="status"><span class="toast-icon">✓</span>已提交到本机影刀运行</div>
  </dialog>
</template>

<style scoped>
.automation-drawer{position:fixed;inset:0 0 0 auto;margin:0;padding:0;width:min(572px,100vw);height:100dvh;max-width:100%;max-height:100dvh;border:0;border-left:1px solid var(--border);color:var(--text);box-shadow:-8px 0 32px rgba(17,24,20,.1);outline:none;overflow:hidden;animation:drawer-slide 200ms ease-out}
.automation-drawer[open]{display:grid;grid-template-rows:auto 1fr auto;grid-template-columns:minmax(0,1fr)}
.automation-drawer::backdrop{background:rgba(17,24,20,.42);animation:drawer-fade 200ms ease-out}
.automation-drawer.closing{pointer-events:none;animation:drawer-return 180ms ease-in forwards}
.automation-drawer.closing::backdrop{animation:drawer-fade 180ms ease-in reverse forwards}
@keyframes drawer-slide{from{transform:translateX(100%)}to{transform:none}}
@keyframes drawer-return{from{transform:none}to{transform:translateX(100%)}}
@keyframes drawer-fade{from{opacity:0}to{opacity:1}}
header, footer,.result,.record{display:flex;gap:10px;align-items:center}
header{justify-content:space-between;min-height:62px;padding:14px 24px;border-bottom:1px solid var(--border-soft)}
header h2{font-size:17px;font-weight:600;color:#162e22;margin:0}
.drawer-header-actions{display:flex;align-items:center;gap:8px}
.header-edit-btn{height:32px;padding:0 10px;border:1px solid transparent;border-radius:8px;background:transparent;color:#486053;font:inherit;font-size:13px;font-weight:500;cursor:pointer;transition:background-color 140ms ease,color 140ms ease}
.header-edit-btn:hover{background:#eef5f0;color:var(--brand-strong)}
.header-divider{width:1px;height:16px;background:var(--border)}
.automation-drawer .modal-close{border-radius:8px;color:#5c7065}
.automation-drawer .modal-close:hover{background:#f0f4f1;color:var(--ink)}
footer{border-top:1px solid var(--border-soft);background:#fcfdfc;padding:14px 24px;justify-content:flex-end;flex-wrap:wrap;gap:10px}
footer .button{min-height:38px;border-radius:9px;padding-inline:14px;font-size:13.5px}
footer .unfollow{margin-right:auto;background:transparent;border-color:transparent;color:var(--muted);padding-inline:6px;min-height:34px}
footer .unfollow:hover:not(:disabled){background:var(--coral-soft);border-color:transparent;color:var(--state-failed)}
footer .danger:not(.unfollow):hover:not(:disabled){background:var(--coral-soft);border-color:#dc9686}
.footer-icon-btn{display:inline-flex;align-items:center;gap:6px}
.footer-icon-btn svg{width:15px;height:15px;flex:none}
.project-name{display:block;overflow-wrap:anywhere}
.meta-project-link{display:inline-flex;align-items:center;gap:5px;max-width:100%;color:var(--brand-strong);font-weight:500}
.meta-project-link:hover{text-decoration:underline;text-underline-offset:3px}
.meta-project-link svg{width:15px;height:15px;flex:none}
.related-tables{font-family:Consolas,"SFMono-Regular",monospace;font-size:13px;color:#2a4034}
.related-tables summary{cursor:pointer;color:var(--brand-strong);font-family:var(--font-sans, sans-serif);font-size:13.5px}
.related-tables details[open] summary{margin-bottom:6px}
.related-tables details div{user-select:all}
.drawer-body{padding:20px 24px 24px;min-height:0;overflow:auto;overflow-wrap:anywhere}
h2{font-size:var(--workspace-item-title);margin:0;overflow-wrap:anywhere}
.maintenance-switch + .section-heading{margin-top:7px}
.section-heading{margin:16px 0 0;border-top:1px solid var(--border-soft);font-size:14.5px;font-weight:600;line-height:1.45;color:#1c3327}
.section-heading button{display:flex;align-items:center;justify-content:space-between;width:100%;border:0;background:none;color:inherit;font:inherit;cursor:pointer;padding:14px 0;text-align:left}
.section-heading button::after{content:'';width:7px;height:7px;border:solid var(--muted);border-width:0 1.5px 1.5px 0;transform:rotate(-45deg);margin-right:4px}
.section-heading button[aria-expanded=true]::after{transform:rotate(45deg)}
dl.meta-card{display:grid;grid-template-columns:78px 1fr;gap:11px 14px;font-size:13.5px;margin:14px 0 0;padding:13px 16px;border-radius:12px;background:#f7faf8;border:1px solid #e6eee8;align-items:baseline}
.meta-empty{color:var(--muted)}
.extra-plans{border-bottom:1px solid var(--border-soft);padding:10px 0;margin-top:10px;color:var(--muted);font-size:13px}
dt,small,.result{color:var(--muted)}
dd{margin:0;min-width:0}
.drawer-msg,.log > p,.extra-plans > p,.confirm-rerun > p{color:var(--muted);font-size:14px;white-space:pre-wrap;margin:8px 0 0}
.hint{background:var(--surface-subtle);padding:12px 14px;border-radius:10px;color:var(--ink);font-size:14px;white-space:pre-wrap;margin:12px 0 0}
article{border-top:1px solid var(--border-soft);padding:12px 0;font-size:14px}
.plain{color:var(--brand-strong);border:none;background:none;padding:2px 4px;cursor:pointer;font-size:13.5px}
.plain:hover:not(:disabled){text-decoration:underline;text-underline-offset:3px}
.record button{margin-left:auto}
.retry-record{padding:0 0 12px;font-size:14px}
.run-time{font-variant-numeric:tabular-nums;color:var(--ink)}
.run-machine{color:var(--muted);font-size:13px}
.run-reason{margin:6px 0 0;font-size:13px;line-height:1.55;color:var(--muted);white-space:pre-wrap}
.log{margin-top:10px;padding:0;background:none}
.log > button{margin:6px 10px 0 0}
.log-actions{display:flex;align-items:center;flex-wrap:wrap;gap:10px;margin-top:6px}
.log-actions .plain{padding:2px 2px}
.maintenance-card{margin-top:8px;padding:10px 13px 11px;border-radius:9px;background:#f3faf6;border:1px solid #cce6d5;border-left:3px solid var(--brand);color:#1b3628}
.maintenance-card-head{display:flex;align-items:center;flex-wrap:wrap;gap:6px;line-height:1.4}
.maintenance-card-check{display:inline-grid;place-items:center;width:16px;height:16px;border-radius:50%;background:var(--brand);color:#fff;flex:none}
.maintenance-card-check svg{width:10px;height:10px}
.maintenance-card-head strong{font-size:13px;font-weight:600;color:#0f5c34}
.maintenance-card-elapsed{margin-left:auto;font-size:12.5px;font-weight:500;color:#416b53;font-variant-numeric:tabular-nums}
.maintenance-card-rows{display:grid;grid-template-columns:32px minmax(0,1fr);gap:4px 10px;margin:7px 0 0;padding-top:7px;border-top:1px solid #dfefe5;font-size:13px;line-height:1.55;align-items:baseline}
.maintenance-card-rows dt{color:#4f725d;font-size:12.5px;font-weight:500;white-space:nowrap}
.maintenance-card-rows dd{margin:0;color:#1b3628;min-width:0;overflow-wrap:anywhere;word-break:break-word}
.log-box{max-height:280px;overflow:auto;overscroll-behavior:contain;padding:14px;background:#17231c;color:#eff9f1;border-radius:9px;color-scheme:dark;font:13px/1.7 Consolas,"SFMono-Regular",monospace;white-space:pre-wrap;word-break:break-word}
.log-line{display:flex;gap:8px;align-items:baseline}
.log-line + .log-line{margin-top:2px}
.log-time{color:#8ea898;flex:none;font-variant-numeric:tabular-nums}
.log-level{color:#8ea898;flex:none}
.log-msg{min-width:0;flex:1;color:#eff9f1}
.log-line.is-error .log-level,.log-line.is-error .log-msg{color:#ffb4a6}
.log-muted{color:#9eb5a6}
a{text-decoration:none}
@media(max-width:500px){header,footer,.drawer-body{padding:14px}footer .button{padding-inline:10px}.record{gap:6px;flex-wrap:wrap}}
@media(prefers-reduced-motion:reduce){.automation-drawer,.automation-drawer.closing,.automation-drawer::backdrop,.automation-drawer.closing::backdrop{animation:none}}
.title-row {display:flex;align-items:center;flex-wrap:wrap;gap:6px 10px}
#watch-title {display:inline-flex;align-items:center;gap:7px;font-size:18px;font-weight:600;letter-spacing:-.01em;color:#142a1f;margin:0;min-width:0}
.provider-note {font-size:12px;color:var(--muted);flex:none}
.source-pill{background:#f2f4f3;color:var(--muted);border:1px solid #e4e8e5;padding:1px 8px;border-radius:999px;font-size:12px;font-weight:500;line-height:18px;flex:none}
.hint.danger {color:#61261a;background:#fff8f6;border:1px solid #f3d6cf;border-left:3px solid #d4523d;margin-top:12px;font-size:13.5px;line-height:1.65}
summary {cursor:pointer}
summary span {float:right}
.issue-actions .button {padding-inline:12px;font-size:13.5px}
.confirm-rerun {background:var(--surface-subtle);font-size:14px;line-height:1.65;max-height:50dvh;overflow:auto}
.confirm-rerun>span,.confirm-rerun p {width:100%;overflow-wrap:anywhere}
.confirm-rerun strong {display:inline-block;max-width:100%;vertical-align:top}
.confirm-rerun small {display:block;font-size:13px;margin-top:2px}
.confirm-rerun p,.retry-record [role=alert] {color:var(--state-failed);margin:0}
.maintenance-detail{margin-top:12px;padding:11px 14px;border-radius:7px;border-left:3px solid var(--border);background:var(--surface-subtle);color:var(--ink);font-size:13px;line-height:1.65}
.maintenance-detail.running{border-color:var(--state-running);background:#f2f7fd}
.maintenance-detail.failed{border-color:var(--state-failed);background:#fff7f5}
.maintenance-detail.success{border-color:var(--brand);background:#f3faf6}
.detail-rows{display:grid;grid-template-columns:max-content minmax(0,1fr);gap:6px 16px;margin:0;align-items:baseline}
.detail-rows dd{white-space:pre-wrap}
.progress-debug{margin-top:7px;font-size:13px;min-height:25px;padding:0}
.rerun-toast {position:absolute;top:8px;bottom:auto;left:50%;right:auto;translate:-50% 0;min-width:0;width:max-content;padding:7px 12px;font-size:14px;pointer-events:none}
@media(max-width:534px){
  .rerun-toast {left:auto;right:49px;translate:none}
  .issue-actions {display:grid;grid-template-columns:repeat(3,minmax(0,1fr))}
  .issue-actions .button {padding-inline:6px}
  .issue-actions .unfollow {grid-column:1/-1;justify-self:start}
}
@media(max-width:355px){
  .automation-drawer:has(.rerun-toast) header h2 {visibility:hidden}
}
</style>

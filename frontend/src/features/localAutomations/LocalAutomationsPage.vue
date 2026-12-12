<script setup>
import { offline } from '../../lib/connection.js'
import { computed, ref, watch } from 'vue'
import { useWorkspaceContext } from '../../workspace/context'
import HarnessIcon from './HarnessIcon.vue'
import { actualRunTime, conversationLink, rejudgeState, runResult, taskKey, todayPlan, useLocalAutomations } from './useLocalAutomations'

const { handleSessionExpired } = useWorkspaceContext()
const { snapshot, error, refreshing, refresh, notificationBusy, notificationError, saveNotifications, rejudgeBusy, rejudgeError, rejudge } = useLocalAutomations(handleSessionExpired)
const software = ref('all')
const selectedKey = ref(null), statusDialog = ref(null)
const sources = computed(() => snapshot.value?.sources || [])
const relevantSources = computed(() => sources.value.filter(source => software.value === 'all' || source.id === software.value))
const failedSources = computed(() => relevantSources.value.filter(source => source.status === 'unavailable'))
const partialSource = computed(() => relevantSources.value.find(source => source.coverage === 'local_only'))
const cards = computed(() => (snapshot.value?.tasks || [])
  .filter(task => software.value === 'all' || task.source_id === software.value)
  .map(task => ({ task, state: todayPlan(task), link: conversationLink(task, snapshot.value.viewer), runTime: actualRunTime(task) })))
const selected = computed(() => cards.value.find(card => taskKey(card.task) === selectedKey.value))
const result = computed(() => selected.value && runResult(selected.value.task))
const rejudgeButton = computed(() => selected.value && rejudgeState(selected.value.task, rejudgeBusy.value))
watch(selected, card => {
  if (card && !statusDialog.value?.open) statusDialog.value?.showModal()
  if (!card) statusDialog.value?.close()
}, { flush: 'post' })
function closeStatus() { statusDialog.value?.close() }
function keepDialogFocus(event) {
  const controls = [...statusDialog.value.querySelectorAll('button:not(:disabled), a[href]')]
  const first = controls[0], last = controls.at(-1)
  if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus() }
  else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus() }
}
const emptyText = computed(() => {
  if (failedSources.value.length) return '暂时无法读取任务'
  if (partialSource.value) return '暂无已接入的任务'
  if (relevantSources.value.some(source => source.status === 'not_found')) return '尚未读到计划'
  return '暂无任务'
})
</script>

<template>
  <section class="local-automations" aria-label="本机定时任务">
    <header class="local-heading">
      <span v-if="snapshot" class="source-machine" :title="snapshot.monitor?.running ? '后台每 30 秒检查，关闭网页仍会继续；电脑和 SpiderFly 需保持运行' : '数据来自运行 SpiderFly 的电脑'">{{ snapshot.machine }}</span>
      <button v-if="snapshot?.monitor" class="local-button notification-toggle" :class="{ enabled: snapshot.monitor.notifications_enabled }" :aria-pressed="snapshot.monitor.notifications_enabled" :disabled="offline || (notificationBusy || (!snapshot.monitor.feishu_configured && !snapshot.monitor.notifications_enabled))" :title="snapshot.monitor.feishu_configured ? '仅通知异常和恢复；开启后不补发历史消息' : '请先在管理配置中设置飞书通知'" @click="saveNotifications(!snapshot.monitor.notifications_enabled)">飞书通知 · {{ snapshot.monitor.notifications_enabled ? '开' : '关' }}</button>
      <button class="local-button refresh-button" :disabled="offline || refreshing" @click="refresh(true)">{{ refreshing ? '刷新中…' : '刷新' }}</button>
    </header>
    <p v-if="error" class="local-error" role="alert">{{ error }}{{ snapshot ? '；当前显示上次记录。' : '' }}</p>
    <p v-if="notificationError || snapshot?.monitor?.notification_hint || snapshot?.monitor?.error" class="local-error" role="status">{{ notificationError || snapshot?.monitor?.notification_hint || snapshot?.monitor?.error }}</p>
    <template v-if="snapshot">
      <div class="source-filters" aria-label="软件来源">
        <button :class="{ chosen: software === 'all' }" :aria-pressed="software === 'all'" @click="software = 'all'">全部</button>
        <button v-for="source in sources" :key="source.id" :class="{ chosen: software === source.id }" :aria-label="source.label" :aria-pressed="software === source.id" @click="software = source.id">
          <HarnessIcon :family="source.family" />{{ source.label }}
          <span v-if="source.installation === 'not_installed'" class="installation-label">未安装</span>
          <span v-else-if="source.installation === 'unknown'" class="installation-label" title="暂时无法确认此电脑的软件安装状态">待检测</span>
          <span v-else-if="source.coverage === 'local_only'" class="partial-label" :title="source.coverage_message">部分接入</span>
        </button>
      </div>
      <p v-if="software === 'codex' && partialSource" class="source-coverage">{{ partialSource.coverage_message }}</p>
      <p v-for="source in failedSources" :key="source.id" class="local-error" role="alert">{{ source.label }}：{{ source.message }}</p>
      <div class="local-task-list">
        <article v-for="{ task, state, link, runTime } in cards" :key="taskKey(task)" class="local-task-card" :aria-label="task.name">
          <div class="task-card-header">
            <div class="task-card-top"><HarnessIcon :family="task.family" /><span class="harness-name">{{ task.source_label }}</span><span v-for="project in task.projects" :key="project.id" class="project-tag" :title="project.path">{{ project.name }}</span></div>
            <span class="frequency-badge" aria-label="运行频率">{{ task.frequency || '频率未知' }}</span>
          </div>
          <h3><button class="task-title" aria-haspopup="dialog" @click="selectedKey = taskKey(task)">{{ task.name }}</button></h3>
          <div class="run-time" :class="{ 'no-run-time': !runTime.datetime }"><span>{{ runTime.label }}</span><time v-if="runTime.datetime" :datetime="runTime.datetime">{{ runTime.value }}</time><strong v-else>{{ runTime.value }}</strong></div>
          <div class="task-card-bottom">
            <button class="state-pill status-button" :class="state.kind" :title="state.hint" :aria-label="'查看状态：' + task.name" aria-haspopup="dialog" @click="selectedKey = taskKey(task)">{{ state.label }} <span aria-hidden="true">›</span></button>
            <a v-if="link.url" class="local-button open-conversation" :href="link.url" :target="link.external ? '_blank' : undefined" rel="noopener noreferrer" :aria-label="'打开原对话：' + task.name">打开原对话 <span aria-hidden="true">↗</span></a>
            <button v-else class="local-button open-conversation" disabled :title="link.hint">{{ link.label }}</button>
          </div>
        </article>
        <p v-if="!cards.length" class="local-empty">{{ emptyText }}</p>
      </div>
    </template>
    <p v-else-if="!error" class="local-empty">正在读取任务…</p>
    <Teleport to="body">
      <dialog ref="statusDialog" class="local-status-dialog" aria-labelledby="local-status-title" aria-describedby="local-status-hint" @close="selectedKey = null" @click.self="closeStatus" @keydown.tab="keepDialogFocus">
        <template v-if="selected">
          <header class="status-heading"><h2 id="local-status-title">{{ selected.task.name }}</h2><button class="local-button status-close" aria-label="关闭状态" autofocus @click="closeStatus">×</button></header>
          <div class="task-card-header">
            <div class="task-card-top"><HarnessIcon :family="selected.task.family" /><span class="harness-name">{{ selected.task.source_label }}</span><span v-for="project in selected.task.projects" :key="project.id" class="project-tag">{{ project.name }}</span></div>
            <span class="frequency-badge" aria-label="运行频率">{{ selected.task.frequency || '频率未知' }}</span>
          </div>
          <div class="run-time status-run-time" :class="{ 'no-run-time': !selected.runTime.datetime }"><span>{{ selected.runTime.label }}</span><time v-if="selected.runTime.datetime" :datetime="selected.runTime.datetime">{{ selected.runTime.value }}</time><strong v-else>{{ selected.runTime.value }}</strong></div>
          <div class="status-result"><div class="status-verdict"><span class="state-pill" :class="result.kind">{{ result.label }}</span><span class="verdict-source">{{ result.provider ? result.provider + ' 判定' : '原软件记录' }}</span></div><p id="local-status-hint">{{ error ? '最新状态暂未刷新，请稍后重试' : result.hint }}</p></div>
          <p v-if="rejudgeError?.key === selectedKey" class="local-error" role="alert">{{ rejudgeError.message }}</p>
          <footer class="status-footer"><button class="local-button" :disabled="offline || rejudgeButton.disabled" :title="rejudgeButton.hint" :aria-busy="Boolean(rejudgeBusy === selectedKey || selected.task.evaluation?.judging)" @click="rejudge(selected.task)">{{ rejudgeButton.label }}</button><a v-if="selected.link.url" class="local-button" :href="selected.link.url" :target="selected.link.external ? '_blank' : undefined" rel="noopener noreferrer">打开原对话 ↗</a><span v-else class="status-link-hint">{{ selected.link.hint }}</span></footer>
        </template>
      </dialog>
    </Teleport>
  </section>
</template>

<style scoped>
.local-automations{min-width:0}
.local-heading{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:12px;margin-bottom:18px}
.source-machine{display:flex;align-items:center;gap:7px;font-size:12px;color:var(--muted)}
.source-machine::before{content:'';width:6px;height:6px;border-radius:50%;background:var(--brand)}
.local-button{display:inline-flex;align-items:center;justify-content:center;gap:6px;flex-shrink:0;border:1px solid #cfdcd2;border-radius:7px;background:#fff;padding:8px 12px;font:inherit;font-size:12px;text-decoration:none;color:var(--brand-strong);cursor:pointer}
.local-button:hover{background:var(--brand-soft);border-color:#a0bca9}
.local-button:disabled{color:var(--muted);background:var(--surface-subtle);cursor:default}
.notification-toggle{margin-left:auto}
.notification-toggle.enabled{background:var(--brand-soft);border-color:var(--brand)}
.refresh-button:first-of-type{margin-left:auto}
.source-filters{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:20px}
.source-filters button{display:flex;align-items:center;gap:7px;padding:8px 12px;border:1px solid var(--border);border-radius:8px;background:#fff;color:var(--ink);font:inherit;font-size:13px;cursor:pointer}
.source-filters button.chosen{border-color:var(--brand);background:var(--brand-soft);color:var(--brand-strong)}
.partial-label,.installation-label,.harness-name{font-size:11px}
.partial-label,.installation-label{color:var(--muted)}
.source-coverage{color:var(--muted);font-size:12px;margin:0 0 18px;line-height:1.6}
.local-task-list{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,340px),1fr));gap:16px;align-items:stretch}
.local-task-card{min-width:0;display:flex;flex-direction:column;padding:20px;background:#fff;border:1px solid #ccd9cf;border-radius:12px;box-shadow:0 2px 5px #26392b05}
.task-card-header{display:flex;align-items:flex-start;justify-content:space-between;gap:12px}
.task-card-top{min-width:0;display:flex;align-items:center;flex-wrap:wrap;gap:7px;color:var(--muted)}
.frequency-badge{flex-shrink:0;padding:3px 9px;border:1px solid #dce5de;border-radius:6px;background:#f3f7f3;color:#42664e;font-size:11px;line-height:1.6;white-space:nowrap}
.project-tag{max-width:100%;padding:2px 7px;border:1px solid #e4e8df;border-radius:5px;background:#f5f6f1;font-size:11px;overflow-wrap:anywhere}
.local-task-card h3{font-size:18px;line-height:1.5;font-weight:600;color:var(--ink);margin:16px 0 12px;overflow-wrap:anywhere}
.run-time{display:flex;align-items:baseline;flex-wrap:wrap;gap:4px 12px;margin-bottom:18px}
.run-time>span{color:var(--muted);font-size:11px}
.run-time time,.run-time strong{color:var(--ink);font-size:16px;font-weight:600;font-variant-numeric:tabular-nums}
.run-time.no-run-time strong{font-size:13px;font-weight:400;color:var(--muted)}
.task-title{border:0;padding:0;background:none;color:inherit;font:inherit;text-align:left;cursor:pointer}
.task-card-bottom{display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-top:auto;padding-top:14px;border-top:1px solid var(--border-soft)}
.state-pill{display:inline-block;padding:4px 8px;border:1px solid #e2e6e0;background:#f3f5f2;border-radius:5px;font-size:12px;line-height:1.5;color:#5c695f}
.state-pill.pending{color:#556d7e;background:#f0f5fa;border-color:#d8e4ed}
.state-pill.running{color:#326b9a;background:#edf5ff;border-color:#c5ddef}
.state-pill.failed{color:#b94332;background:#fff3ef;border-color:#f2c5bb}
.state-pill.review,.state-pill.unknown{color:#967324;background:#fff9e9;border-color:#ebddad}
.state-pill.success{color:#0a7f3a;background:#eafaee;border-color:#bfe3c9}
.status-button{font-family:inherit;cursor:pointer;display:inline-flex;gap:7px;align-items:center}
.status-button:hover{filter:brightness(.97)}
.local-status-dialog{width:460px;max-width:calc(100vw - 32px);max-height:calc(100dvh - 32px);padding:24px;border:1px solid #ccd9cf;border-radius:14px;background:#fff;color:var(--ink);box-shadow:0 16px 64px #14261d26;overflow:auto}
.local-status-dialog::backdrop{background:#1c302745;backdrop-filter:blur(3px)}
.status-heading{display:flex;align-items:flex-start;gap:16px;margin-bottom:12px}
.status-heading h2{margin:0;flex:1;font-size:20px;line-height:1.5;overflow-wrap:anywhere}
.status-close{padding:2px 9px;font-size:22px;line-height:1.4}
.status-result{padding:20px 0}
.status-result p{margin:12px 0 0;color:var(--ink);font-size:14px;line-height:1.7;overflow-wrap:anywhere}
.status-run-time{margin:20px 0 0;padding:14px 16px;border:1px solid #e2e9e3;border-radius:8px;background:#f7f9f6}
.status-run-time time{font-size:18px}
.status-verdict{display:flex;align-items:center;gap:10px}
.verdict-source{color:var(--muted);font-size:12px}
.status-footer{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:10px;padding-top:16px;border-top:1px solid var(--border-soft)}
.status-link-hint{color:var(--muted);font-size:12px;line-height:1.6}
.local-status-dialog a:focus-visible,.local-status-dialog button:focus-visible{outline:2px solid var(--brand);outline-offset:2px}
.local-error{color:#a33b2b;background:#fff5f1;border:1px solid #edd1c9;border-radius:8px;padding:12px;font-size:13px;line-height:1.6}
.local-empty{grid-column:1/-1;padding:40px 20px;margin:0;text-align:center;color:var(--muted);font-size:14px;border:1px dashed #cfd8ce;border-radius:12px;background:#fff}
.local-automations a:focus-visible,.local-automations button:focus-visible{outline:2px solid var(--brand);outline-offset:2px}
@media(max-width:600px){.local-task-card{padding:16px}.source-filters button{padding:8px 10px}}
</style>

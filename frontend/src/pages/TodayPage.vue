<script setup>
import { computed, ref, watch } from 'vue'
import { lastUpdate, offline } from '../lib/connection'
import { tableLabel, formatClock, nextRunText } from '../lib/format'
import { todaySummary, entryTime, activityGroups, scheduleCaption } from '../lib/today'
import { useAutomationRows } from '../workspace/useToday'
import { useWorkspaceContext } from '../workspace/context'
import WorkspaceIcon from '../components/WorkspaceIcon.vue'
import TaskDetailDrawer from '../features/taskCenter/TaskDetailDrawer.vue'
import HostsPage from '../features/hosts/HostsPage.vue'
import AutomationDialogs from '../features/localAutomations/AutomationDialogs.vue'

const { me, isAdmin, navigateTo, openCreate, loadAll, tasks, tasksLoaded, tasksLoadError, viewTaskExecution } = useWorkspaceContext()
const data = useAutomationRows()
const { rows, today, cloud, local } = data
const dialogs = ref(null)
const selection = ref(null)
const remoteRunId = ref(null)
const selectedTask = computed(() => selection.value && tasks.value.find(task => task.id === selection.value.key))
watch(selectedTask, task => { if (!task) selection.value = null })
function inspect(item, log = false) {
  if (item.target === 'tasks') selection.value = { key: item.key, run: log ? item.run : null }
  else dialogs.value.open(item.key, log ? item.job : '')
}
function showActiveRun(task) {
  if (!task.active_remote_run_id) return viewTaskExecution(task)
  if (isAdmin.value) remoteRunId.value = task.active_remote_run_id
}
const refreshing = ref(false)
const choice = ref('')
const date = computed(() => new Date(today.now).toLocaleDateString('zh-CN', {
  timeZone: 'Asia/Shanghai', year: 'numeric', month: 'long', day: 'numeric', weekday: 'long',
}).replace('日', '日　'))
const greeting = computed(() => {
  const hour = Number(formatClock(today.now).slice(0,2))
  return hour < 6 ? '凌晨好' : hour < 12 ? '上午好' : hour < 14 ? '中午好' : hour < 18 ? '下午好' : '晚上好'
})
const tasksReady = computed(() => today.ready && tasksLoaded.value)
const waiting = computed(() => [
  !tasksReady.value && !today.error && !tasksLoadError.value && '任务中心',
  !cloud.loaded.value && (cloud.readingDesktop.value ? '影刀个人触发器' : '影刀'),
  !local.snapshot.value && !local.error.value && 'Codex',
].filter(Boolean))
const pending = computed(() => waiting.value.length > 0)
const hasData = computed(() => tasksReady.value || Boolean(local.snapshot.value) || rows.value.length > 0
  || (cloud.loaded.value && !cloud.error.value && !cloud.personalError.value))
const unavailable = computed(() => [
  (today.error || tasksLoadError.value) && '任务中心',
  (cloud.error.value || cloud.personalError.value || cloud.watches.value.some(w => w.sync_error)) && '影刀',
  (local.error.value || local.snapshot.value?.sources?.some(s => s.id === 'codex' && s.status === 'unavailable')) && 'Codex',
].filter(Boolean))
const summary = computed(() => todaySummary([
  ...(tasksReady.value ? today.python.values() : []), ...rows.value.map(row => row.today),
], today.now))
const facts = computed(() => [
  ['今日计划', summary.value.active.length, '今日有计划或已运行的任务，同一任务或触发器只计一次'],
  ['已成功', summary.value.completed.length, '最近一次运行成功'],
  ['待运行', summary.value.pending.length, '今日有计划，尚无运行记录'],
  ['异常', summary.value.issues.length, '今日最近一次运行失败、超时或状态待确认'],
])
const attention = computed(() => choice.value ? choice.value === 'issues' : !!summary.value.issues.length)
const pages = ref({})
watch([attention, () => today.day], () => { pages.value = {} })
const groups = computed(() => activityGroups(
  attention.value ? summary.value.issues : summary.value.completed, pages.value, !attention.value,
))
function turnPage(group, delta) {
  const next = group.page + delta
  pages.value[group.target] = !attention.value && next === group.count ? null : next
}
const shortcuts = computed(() => [
  isAdmin.value && ['新建任务','plusfile', () => openCreate()],
  ['新增关注','pluscalendar', () => today.go('local-automations','create')],
  ['运行记录','history', () => navigateTo('runtime')],
  isAdmin.value && ['宿主机','desktop', () => navigateTo('management','hosts')],
].filter(Boolean))
const showLog = e => e.job || (e.run && (e.run.kind === 'local' || isAdmin.value))
function message(item, full = false) {
  if (item.issue) return item.hint || (item.label === '超时' ? '运行超时，任务已停止' : '查看运行详情')
  return item.tables.length ? '关联数据表　' + (full ? item.tables.join('、') : tableLabel(item.tables)) : scheduleCaption(item, item.time)
}
async function refresh() {
  refreshing.value = true
  try { await Promise.all([loadAll({ quiet: true }), today.refresh(), cloud.load(), local.refresh(true)]) }
  finally { refreshing.value = false }
}
</script>

<template>
  <Teleport defer to="#workspace-tools">
    <span v-if="lastUpdate" class="update">更新于 {{ formatClock(lastUpdate) }}</span>
    <button class="center-icon" aria-label="刷新" title="刷新" :disabled="offline || refreshing" @click="refresh">
      <WorkspaceIcon name="refresh" />
    </button>
  </Teleport>
  <div class="view-stack home">
    <section class="welcome">
      <img src="../assets/morning.png" alt="">
      <div class="greeting">
        <div class="date"><WorkspaceIcon name="calendar" />{{ date }}</div>
        <h2>{{ greeting }}，{{ me.display_name || me.username }}</h2>
        <div class="facts">
          <div v-for="[label, count, hint] in facts" :key="label" class="figure" :title="hint" :class="{warn:label==='异常' && count}">
            <strong>{{ hasData ? count : '—' }}</strong><span>{{ label }}</span>
          </div>
        </div>
        <div v-if="summary.inProgress.length || summary.remaining" class="extra-states">
          <span v-if="summary.inProgress.length">进行中 {{ summary.inProgress.length }} 项</span>
          <span v-if="summary.remaining">其他状态 {{ summary.remaining }} 项</span>
        </div>
      </div>
    </section>
    <div v-if="pending || unavailable.length" role="status" class="partial">
      <span v-if="pending">正在读取 {{ waiting.join('、') }}。</span>
      <span v-if="unavailable.length">{{ unavailable.join('、') }}数据暂不完整。</span>
      <span v-if="hasData">当前只汇总已读取的记录。</span>
    </div>
    <div class="dashboard">
      <div class="panel activity" :class="{'compact-feed': !attention}">
        <div class="feedhead"><h3>今日动态</h3>
          <div class="toggle">
            <button :class="{on:attention}" :aria-pressed="attention" @click="choice='issues'">待处理</button>
            <button :class="{on:!attention}" :aria-pressed="!attention" @click="choice='completed'">最近完成</button>
          </div>
        </div>
        <section v-for="group in groups" :key="group.target" class="part">
          <div class="source">
            <button class="source-link" :aria-label="'进入' + group.name" @click="today.go(group.target,attention ? 'issues' : 'list')">
              <span><WorkspaceIcon :name="group.icon" />{{ group.name }}<small v-if="group.count > 1">{{ group.total }} 项</small></span>
              <WorkspaceIcon name="arrowright" />
            </button>
            <div v-if="group.count > 1" class="pager" role="group" :aria-label="group.name + '翻页'">
              <button :aria-label="group.name + '上一页'" title="更早" :disabled="group.page === 1" @click="turnPage(group,-1)">
                <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M10 3 5 8l5 5"/></svg>
              </button>
              <span aria-live="polite">{{ group.page }} / {{ group.count }}</span>
              <button :aria-label="group.name + '下一页'" title="更晚" :disabled="group.page === group.count" @click="turnPage(group,1)">
                <svg viewBox="0 0 16 16" aria-hidden="true"><path d="m6 3 5 5-5 5"/></svg>
              </button>
            </div>
          </div>
          <div class="entries" :style="{ '--slots':group.slots }">
          <button v-for="item in group.items" :key="item.key" class="entry" @click="inspect(item, true)">
            <span class="flag" :class="{ok:item.success}"><WorkspaceIcon :name="item.success ? 'check' : item.label==='超时' ? 'clockalert' : 'bad'"/></span>
            <span class="job">
              <span class="task-name" :title="item.name">{{ item.name }}</span>
              <span class="message"><span :class="item.issue ? 'fail' : 'success'">{{ item.label }}</span><em :title="message(item, true)">{{ message(item) }}</em></span>
            </span>
            <time>{{ entryTime(item) }}</time><span class="viewlog">{{ showLog(item) ? '查看日志' : '查看详情' }} 〉</span>
          </button>
          </div>
        </section>
        <div v-if="!groups.length" class="blank"><WorkspaceIcon :name="attention ? 'check' : 'history'" />
          {{ pending ? '正在读取今日记录…' : attention ? '暂无待处理的异常' : '今天还没有完成的任务' }}
        </div>
      </div>
      <div class="railcol">
        <section class="panel quick">
          <h3>快捷操作</h3>
          <div class="quickrow">
            <button v-for="([name,icon,action],i) in shortcuts" :key="icon" @click="action()">
              <span :class="['tile','i'+i]"><WorkspaceIcon :name="icon" /></span>{{ name }}
            </button>
          </div>
        </section>
        <section class="panel upcoming">
          <div class="top"><h3>接下来</h3><span class="minor">北京时间</span></div>
          <div v-if="summary.upcoming.length" class="times">
            <button v-for="item in summary.upcoming" :key="item.key" class="point" @click="inspect(item)">
              <time>{{ formatClock(item.next) }}</time><span class="rail"><i></i></span>
              <span><strong :title="item.name">{{ item.name }}</strong><small>{{ scheduleCaption(item, item.next) }}</small></span>
            </button>
          </div>
          <div v-else class="blank">{{ pending ? '正在读取计划…' : '今天暂无后续定时计划' }}</div>
        </section>
      </div>
    </div>
  </div>
  <TaskDetailDrawer v-if="selectedTask" :key="selectedTask.id" :task="selectedTask" :initial-run="selection.run"
    :next-run="nextRunText(selectedTask)" @view-run="showActiveRun" @close="selection = null" />
  <HostsPage v-if="remoteRunId && isAdmin" :key="remoteRunId" drawer-only :open-run-id="remoteRunId" @close="remoteRunId = null" />
  <AutomationDialogs ref="dialogs" :sources="data" />
</template>

<style scoped>
.home { min-width:0; grid-template-columns:minmax(0,1fr) }
:where(.home) button { border:0; background:transparent; color:inherit; cursor:pointer; padding:0; font:inherit }
:where(.home) h2,:where(.home) h3 { margin:0; color:inherit }
.home .top { display:flex; align-items:center; justify-content:space-between }
.update,.minor,.partial { color:var(--muted);font-size:13px }
.update { border-left:1px solid var(--border);padding-left:15px }
.home .source,.entry,.point { width:100%;text-align:left }
.home button:is(.entry,.point):hover .task-name,.home .point:hover strong,.quickrow button:hover { color:var(--brand-strong) }
.source:has(.source-link:hover) { background:#edf5ef }
.home .job,.point>span,.message em {min-width:0}
.home .task-name,.point strong,.message em {display:block;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-style:normal}
.message span {flex:none}
.home .tile svg {width:22px;height:22px}
.home .blank {display:flex;align-items:center;justify-content:center;flex-direction:column;gap:14px;min-height:165px;height:75%;font-size:14px;color:var(--muted)}
.blank svg {height:38px;width:38px;color:#97b9a9}
.date,.viewlog,.source span,.source,.feedhead,.message,.toggle,.figure,.quickrow button{display:flex;align-items:center}
.view-stack{gap:22px}.welcome{position:relative;isolation:isolate;overflow:hidden;border-radius:18px;background:#e7f7ed;height:224px;display:flex;align-items:center}.welcome img{height:100%;width:67%;object-fit:cover;object-position:center center;position:absolute;right:0;top:0;z-index:-1;mask-image:linear-gradient(to right,transparent 0%,#000 30%)}
.welcome:after{position:absolute;content:'';inset:0;border:1px solid #1b824710;border-radius:inherit;pointer-events:none}
.greeting{padding-left:36px;color:#153f30}
.extra-states { display:flex; gap:16px; margin-top:10px; font-size:13px; color:#365946 }
.date{gap:8px;font-size:14px;font-weight:500;color:#466656}
.greeting h2{font-size:29px;font-weight:600;letter-spacing:.4px;margin-top:6px;line-height:1.5}
.facts{display:flex;align-items:center;margin-top:25px;gap:0}
.figure{position:relative;flex-direction:column;align-items:flex-start;gap:4px;min-width:108px;padding-left:29px}.figure:first-child{padding-left:0;min-width:90px}.figure:before{position:absolute;left:0;top:10px;width:1px;height:36px;content:'';background:#badcc9}.figure:first-child:before{display:none}
.figure strong{font:600 29px/1.12 'Segoe UI',Arial,sans-serif;letter-spacing:-.5px}.figure span{font-size:14px;color:#455e50}.figure.warn strong{color:#c84235}
.dashboard{display:grid;grid-template-columns:minmax(0,1.82fr) minmax(355px,1fr);gap:22px;align-items:stretch}
.panel{border-radius:15px;background:#fff;border:1px solid var(--border);box-shadow:0 2px 5px #18482404;min-width:0}
.railcol{display:flex;flex-direction:column;gap:20px}
h3{font-size:18px}
.activity,.quick,.upcoming{padding:22px 26px}
.feedhead,.source{justify-content:space-between}
.feedhead{height:34px}
.toggle{gap:1px;border-radius:8px;background:#f2f5f3;color:#5c6c63;padding:3px;font-size:13px}
.toggle button{padding:4px 14px;border-radius:6px;min-width:72px}
.toggle button.on{background:#fff;color:#067444;font-weight:600;box-shadow:0 1px 4px #2552391c}
.source{margin:20px 0 0;background:#f5f8f6;border-radius:7px;font-size:14px;color:#43594d;font-weight:600;position:relative}
.source-link{display:flex;align-items:center;justify-content:space-between;width:100%;min-height:40px;padding:0 12px;border-radius:inherit}
.source-link span{gap:8px}.source-link svg{color:#577666}
.source-link small,.pager{color:#60746a;font-size:13px;font-weight:400;font-variant-numeric:tabular-nums;white-space:nowrap}
.pager{position:absolute;right:42px;display:flex;align-items:center;gap:2px}
.pager::after{content:'';height:15px;width:1px;margin-left:5px;background:#d9e5dd}
.pager button{display:grid;place-items:center;height:32px;width:30px;border-radius:6px;color:var(--brand-strong)}
.pager button:disabled{color:#b2c1b8;cursor:default}
.pager button:enabled:hover{background:#e0efe5}
.pager svg{width:15px;height:15px;fill:none;stroke:currentColor;stroke-width:1.6;stroke-linecap:round;stroke-linejoin:round}
.activity{--row-height:92px}
.entries{min-height:calc(var(--slots) * var(--row-height))}
.entry{display:grid;grid-template-columns:36px minmax(0,1fr) 64px 92px;gap:14px;align-items:center;padding:0 8px;height:var(--row-height)}
.entry+.entry{border-top:1px solid var(--border-soft)}
.flag{display:grid;place-items:center;border-radius:50%;width:36px;height:36px;background:#fff0ec;color:#c24330}.flag.ok{background:#e6f7ee;color:#07854c}
.task-name{font-size:15px;font-weight:500;white-space:nowrap;text-overflow:ellipsis;overflow:hidden}
.message{font-size:13px;color:#606e66;gap:9px;margin-top:4px}
.message .fail{color:#bf3d2b}.message .success{color:#08783c}.message span:after{content:'';display:inline-block;width:1px;height:12px;vertical-align:-1px;background:#dae1dd;margin-left:9px}
.entry time{font:15px 'Segoe UI',sans-serif;color:#54695c;text-align:center}
.viewlog{font-size:14px;color:#04743b;gap:5px;justify-content:flex-end}
.part+.part .source{margin-top:4px}
.quickrow{display:flex;align-items:center;justify-content:space-between;margin:18px 2px 0;gap:8px}
.quickrow button{flex-direction:column;gap:9px;color:#263a2d;font-size:14px;min-width:62px}
.tile{width:43px;height:43px;border-radius:13px;display:grid;place-items:center}
.i0{background:#e5f7eb;color:#058347}.i1{background:#fff0e6;color:#c75a1c}.i2{background:#e9f2fc;color:#366ebe}.i3{background:#f1edfc;color:#7951ad}
.upcoming{flex:1;display:flex;flex-direction:column}
.times{padding-top:23px;display:grid;grid-auto-rows:minmax(70px,auto);align-content:start}
.point{position:relative;display:grid;grid-template-columns:53px 14px minmax(0,1fr);gap:15px;align-items:start;min-height:72px}
.point:last-child{min-height:55px}.point time{font:600 17px/24px 'Segoe UI',sans-serif}
.point:first-child time{color:#05783d}
.point strong{font-size:15px;font-weight:500}
.point small{display:block;color:var(--muted);font-size:13px;margin-top:4px}
.rail{align-self:stretch;position:relative;display:flex;justify-content:center}
.point:not(:last-child) .rail:before{position:absolute;content:'';width:1px;top:16px;bottom:-10px;background:#dce7e0}
.rail i{position:relative;top:8px;width:9px;height:9px;background:#fff;border:2px solid #adc6b7;border-radius:50%}
.point:first-child i{background:#0c9753;border-color:#0c9753;box-shadow:0 0 0 4px #def5e8}
.compact-feed{--row-height:78px}.compact-feed .source{margin-top:14px}
@media(max-width:1390px){.activity,.quick,.upcoming{padding-inline:20px}.dashboard{gap:17px}.entry{gap:9px;grid-template-columns:35px minmax(0,1fr) 54px 82px}}


@media(max-width:1100px){
 .dashboard{grid-template-columns:minmax(0,1fr)}
 .railcol{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}
 .quickrow{display:grid;grid-template-columns:repeat(2,1fr);row-gap:14px}
 .figure{min-width:87px;padding-left:18px}
}
@media(max-width:740px){
 .update{display:none}
 .home{gap:14px}.welcome{height:195px;border-radius:14px}
 .greeting{padding:16px;max-width:100%}.greeting h2{font-size:21px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
 .welcome img{width:80%;height:55%;mask-image:linear-gradient(to left,black,transparent 70%),linear-gradient(black 65%,transparent);mask-composite:intersect;object-position:75% 50%}
 .date{font-size:12px}.facts{margin-top:24px}.figure,.figure:first-child{min-width:0;flex:1;padding-left:14px}.figure:first-child{padding:0}
 .greeting{width:100%}.figure strong{font-size:23px}.figure span{font-size:12px}
 .railcol{display:flex}.quickrow{display:flex;margin-inline:0}.quickrow button{font-size:13px;min-width:0}
 .activity,.quick,.upcoming{padding:16px}.toggle button{padding:4px 8px;min-width:60px}
 .activity{--row-height:76px}
 .entry{grid-template-columns:28px minmax(0,1fr) 44px;gap:8px;padding:0}
 .flag{width:28px;height:28px}.viewlog{display:none}.task-name,.entry time{font-size:14px}
 .message{font-size:12px}.home .blank{height:auto}
}
@media(max-width:420px){
 .source-link{font-size:13px;padding:0 8px}.source-link span{gap:5px}.source-link small{font-size:12px}
 .pager{right:32px;font-size:12px;gap:0}.pager::after{margin-left:0}
 .pager button{width:26px}
}
@media(max-width:360px){.source-link span svg{display:none}}
</style>

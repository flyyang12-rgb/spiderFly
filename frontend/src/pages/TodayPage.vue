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
const { rows, today, cloud } = data
const dialogs = ref(null)
const selection = ref(null)
const remoteRunId = ref(null)
const selectedTask = computed(() => selection.value && tasks.value.find(task => task.id === selection.value.key))
watch(selectedTask, task => { if (!task) selection.value = null })
function inspect(item, log = false) {
  if (item.target === 'tasks') selection.value = { key: item.key, run: log ? item.run : null }
  else dialogs.value.open(item.key, log && !item.recovered ? item.job : '')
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
  !tasksReady.value && !today.error && !tasksLoadError.value && 'Python 任务',
  !cloud.loaded.value && (cloud.readingDesktop.value ? '影刀个人触发器' : '影刀'),
].filter(Boolean))
const pending = computed(() => waiting.value.length > 0)
const hasData = computed(() => tasksReady.value || rows.value.length > 0
  || (cloud.loaded.value && !cloud.error.value && !cloud.personalError.value))
const unavailable = computed(() => [
  (today.error || tasksLoadError.value) && 'Python 任务',
  (cloud.error.value || cloud.personalError.value || cloud.watches.value.some(w => w.sync_error)) && '影刀',
].filter(Boolean))
const summary = computed(() => todaySummary([
  ...(tasksReady.value ? today.python.values() : []), ...rows.value.map(row => row.today),
], today.now))
const facts = computed(() => [
  ['今日计划', summary.value.active.length, '今日有计划或已运行的任务，同一任务或触发器只计一次', 'total'],
  ['已成功', summary.value.completed.length, '最近一次运行成功', 'ok'],
  ...(summary.value.resolved.length ? [['已处理', summary.value.resolved.length, '今日异常已手动标记处理', 'handled']] : []),
  ...(summary.value.inProgress.length ? [['进行中', summary.value.inProgress.length, '正在运行或等待启动', 'running']] : []),
  ['待运行', summary.value.pending.length, '今日有计划，尚无运行记录', 'pending'],
  ['异常', summary.value.issues.length, '今日最近一次运行失败、超时或状态待确认', 'danger'],
  ...(summary.value.remaining ? [['其他', summary.value.remaining, '已停止、已取消或其他状态', 'pending']] : []),
])
const healthLamp = computed(() => {
  if (summary.value.issues.length) return { state: 'danger', text: summary.value.issues.length + ' 项异常待处理', action: true }
  if (unavailable.value.length) return { state: 'warn', text: unavailable.value.join('、') + '数据暂不完整', action: false }
  if (summary.value.inProgress.length) return { state: 'running', text: summary.value.inProgress.length + ' 项运行中', action: false }
  if (pending.value) return { state: 'syncing', text: '正在同步 ' + waiting.value.join('、'), action: false }
  if (hasData.value) return { state: 'ok', text: '今日运行正常', action: false }
  return { state: 'syncing', text: '正在读取', action: false }
})
function groupLamp(target) {
  if (summary.value.issues.some(i => i.target === target)) return 'danger'
  if (summary.value.inProgress.some(i => i.target === target)) return 'running'
  return 'ok'
}
const attention = computed(() => choice.value ? choice.value === 'issues' : !!summary.value.issues.length)
const pages = ref({})
watch([attention, () => today.day], () => { pages.value = {} })
const groups = computed(() => activityGroups(
  attention.value ? summary.value.issues : summary.value.finished, pages.value, !attention.value,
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
const showLog = e => (e.job && !e.recovered) || (e.run && (e.run.kind === 'local' || isAdmin.value))
function message(item, full = false) {
  if (item.recovered && item.success) return item.recovered.machine ? item.recovered.machine + ' · 重跑成功' : '本机影刀重跑通过'
  if (item.issue) return item.hint || '原因待确认，请查看日志'
  if (item.resolved && item.issueSource?.startsWith('yingdao_')) return item.resolved.note || '已处理'
  if (item.resolved) return item.resolved.note || (item.resolved.shared && item.resolved.resolved_by_name ? '由 ' + item.resolved.resolved_by_name + ' 标记已处理' : '已手动标记已处理')
  const tables = (item.tables || []).filter(t => t && t !== '-' && t !== '—')
  return tables.length ? '关联数据表　' + (full ? tables.join('、') : tableLabel(tables)) : scheduleCaption(item, item.time)
}
async function refresh() {
  refreshing.value = true
  try { await Promise.all([loadAll({ quiet: true }), today.refresh(), cloud.load()]) }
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
        <div class="hero-meta">
          <div class="date"><WorkspaceIcon name="calendar" />{{ date }}</div>
          <button v-if="healthLamp.action" type="button" class="health-lamp clickable" :class="healthLamp.state" @click="choice='issues'">
            <i class="lamp-dot"></i>{{ healthLamp.text }}
          </button>
          <span v-else class="health-lamp" :class="healthLamp.state" role="status">
            <i class="lamp-dot"></i>{{ healthLamp.text }}
          </span>
        </div>
        <h2>{{ greeting }}，{{ me.display_name || me.username }}</h2>
        <div class="facts">
          <div v-for="[label, count, hint, tone] in facts" :key="label" class="figure" :title="hint"
            :class="{ warn: label === '异常' && count, ok: label === '已成功' && count, quiet: hasData && !count && label !== '今日计划' }">
            <strong>{{ hasData ? count : '—' }}</strong>
            <span><i v-if="tone !== 'total'" class="kpi-dot" :class="[tone, { lit: hasData && count > 0 }]"></i>{{ label }}</span>
          </div>
        </div>
      </div>
    </section>
    <div v-if="unavailable.length" role="status" class="partial">
      <span>{{ unavailable.join('、') }}数据暂不完整，当前仅展示已读取的记录。</span>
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
              <span><WorkspaceIcon :name="group.icon" />{{ group.name }}<i class="group-lamp" :class="groupLamp(group.target)" :title="groupLamp(group.target)==='danger' ? '有异常待处理' : groupLamp(group.target)==='running' ? '有任务运行中' : '运行正常'"></i><small v-if="group.count > 1">{{ group.total }} 项</small></span>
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
            <span class="flag" :class="{ok:item.success, handled:item.resolved}"><WorkspaceIcon :name="item.success || item.resolved ? 'check' : item.label==='超时' ? 'clockalert' : 'bad'"/></span>
            <span class="job">
              <span class="task-name" :title="item.name">{{ item.name }}</span>
              <span class="message"><span v-if="!item.issue" :class="item.resolved ? 'handled' : 'success'">{{ item.label }}</span><em :class="{fail:item.issue}" :title="message(item, true)">{{ message(item) }}</em></span>
            </span>
            <time>{{ entryTime(item) }}</time><span class="viewlog">{{ showLog(item) ? '查看日志' : '查看详情' }}<svg viewBox="0 0 16 16" aria-hidden="true"><path d="m6 3.5 4.5 4.5L6 12.5"/></svg></span>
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
.home { min-width:0; grid-template-columns:minmax(0,1fr); font-family:var(--list-text-font) }
:where(.home) button { border:0; background:transparent; color:inherit; cursor:pointer; padding:0; font:inherit }
:where(.home) h2,:where(.home) h3 { margin:0; color:inherit }
.home .top { display:flex; align-items:center; justify-content:space-between }
.update,.minor { color:var(--muted);font-size:13px }
.partial { padding:9px 14px; border-radius:10px; background:#fffaf0; border:1px solid #f0dfb8; color:#8f560d; font-size:13px }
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
.view-stack{gap:22px}
.welcome{position:relative;isolation:isolate;overflow:hidden;border-radius:18px;background:linear-gradient(105deg,#e4f6eb 0%,#eaf8ef 38%,#dbf4e9 73%);height:224px;display:flex;align-items:center;box-shadow:0 12px 28px -18px rgba(15,68,41,.22),inset 0 1px 0 rgba(255,255,255,.78)}
.welcome img{height:100%;object-fit:contain;object-position:right center;position:absolute;right:0;top:0;z-index:-1;mask-image:linear-gradient(to right,transparent,#000 28%);background:#dbf4e9}
.welcome:after{position:absolute;content:'';inset:0;border:1px solid rgba(22,120,64,.14);border-radius:inherit;pointer-events:none}
.greeting{padding-left:34px;color:#123a2b}
.hero-meta{display:flex;align-items:center;flex-wrap:wrap;gap:10px 14px}
.date{gap:7px;font-size:13px;font-weight:500;color:#3d6250;letter-spacing:.2px}
.health-lamp{display:inline-flex;align-items:center;gap:6px;padding:3px 10px 3px 8px;border-radius:999px;font-size:12px;font-weight:500;background:rgba(255,255,255,.72);border:1px solid rgba(255,255,255,.9);color:#2d5a43;backdrop-filter:blur(6px)}
.health-lamp.clickable:hover{background:#fff}
.health-lamp.danger{background:#fff3f0;border-color:#f4c7be;color:#b83827}
.health-lamp.warn{background:#fff9eb;border-color:#efd8a3;color:#9a5b0c}
.health-lamp.running{background:#eef5fd;border-color:#c6ddf7;color:#1d60b0}
.health-lamp.syncing{color:#4f6b5c}
.lamp-dot{width:7px;height:7px;border-radius:50%;flex:none;background:#10a352;box-shadow:0 0 0 3px rgba(16,163,82,.18)}
.health-lamp.danger .lamp-dot{background:#d94235;box-shadow:0 0 0 3px rgba(217,66,53,.2);animation:lamp-pulse 1.8s ease-in-out infinite}
.health-lamp.warn .lamp-dot{background:#d98b16;box-shadow:0 0 0 3px rgba(217,139,22,.18)}
.health-lamp.running .lamp-dot{background:#216ac0;box-shadow:0 0 0 3px rgba(33,106,192,.2);animation:lamp-pulse 1.8s ease-in-out infinite}
.health-lamp.syncing .lamp-dot{background:#5c9477;box-shadow:0 0 0 3px rgba(92,148,119,.18);animation:lamp-pulse 1.4s ease-in-out infinite}
.greeting h2{font-size:27px;font-weight:600;letter-spacing:-.01em;margin-top:6px;line-height:1.36;color:#103829}
.facts{display:inline-flex;align-items:stretch;margin-top:18px;padding:11px 6px;border-radius:14px;background:rgba(255,255,255,.64);backdrop-filter:blur(10px);-webkit-backdrop-filter:blur(10px);border:1px solid rgba(255,255,255,.88);box-shadow:0 6px 18px -10px rgba(15,64,39,.18)}
.figure{position:relative;flex-direction:column;align-items:center;text-align:center;gap:3px;min-width:94px;padding:2px 22px}
.figure:before{position:absolute;left:0;top:8px;bottom:8px;width:1px;content:'';background:rgba(22,94,56,.13)}
.figure:first-child:before{display:none}
.figure strong{font:600 28px/1.15 var(--list-data-font);font-variant-numeric:tabular-nums;letter-spacing:-.02em;color:#113a2a}
.figure.ok strong{color:#067444}
.figure.quiet strong{color:#8aa295;font-weight:500}
.figure span{display:inline-flex;align-items:center;gap:5px;font-size:13px;color:#4f6b5c;white-space:nowrap}
.figure.warn strong{color:#c84235}
.kpi-dot{width:6px;height:6px;border-radius:50%;flex:none;background:#b9c9c0}
.kpi-dot.ok.lit{background:#10a352}
.kpi-dot.handled.lit{background:#2b8a66}
.kpi-dot.running.lit{background:#216ac0;animation:lamp-pulse 1.8s ease-in-out infinite}
.kpi-dot.pending.lit{background:#d48f22}
.kpi-dot.danger.lit{background:#d94235;box-shadow:0 0 0 2px rgba(217,66,53,.2);animation:lamp-pulse 1.8s ease-in-out infinite}
.group-lamp{width:7px;height:7px;border-radius:50%;flex:none;background:#10a352;box-shadow:0 0 0 2.5px rgba(16,163,82,.16)}
.group-lamp.running{background:#216ac0;box-shadow:0 0 0 2.5px rgba(33,106,192,.18);animation:lamp-pulse 1.8s ease-in-out infinite}
.group-lamp.danger{background:#d94235;box-shadow:0 0 0 2.5px rgba(217,66,53,.2);animation:lamp-pulse 1.8s ease-in-out infinite}
@keyframes lamp-pulse{0%,100%{opacity:1;transform:scale(1)}50%{opacity:.55;transform:scale(.88)}}
@media(prefers-reduced-motion:reduce){.lamp-dot,.kpi-dot,.group-lamp{animation:none !important}}
.dashboard{display:grid;grid-template-columns:minmax(0,1.82fr) minmax(355px,1fr);gap:22px;align-items:stretch}
.panel{border-radius:16px;background:#fff;border:1px solid #e4eae5;box-shadow:0 1px 2px rgba(17,46,30,.03),0 8px 22px -14px rgba(17,46,30,.09);min-width:0}
.railcol{display:flex;flex-direction:column;gap:20px}
h3{font-size:17px;font-weight:600;color:#183326;letter-spacing:-.01em}
.activity,.quick,.upcoming{padding:22px 24px}
.feedhead,.source{justify-content:space-between}
.feedhead{height:34px}
.toggle{gap:2px;border-radius:10px;background:#eff3f0;border:1px solid #e4ebe6;color:#5c6c63;padding:3px;font-size:13px}
.toggle button{padding:4px 14px;border-radius:7px;min-width:72px;transition:background-color .15s ease,color .15s ease,box-shadow .15s ease}
.toggle button:hover:not(.on){color:#1b3e2d}
.toggle button.on{background:#fff;color:#067444;font-weight:600;box-shadow:0 1px 3px rgba(16,56,35,.11)}
.source{margin:18px 0 4px;background:#f4f8f5;border:1px solid #e7efe9;border-radius:10px;font-size:13.5px;color:#395244;font-weight:600;position:relative;transition:background-color .14s ease,border-color .14s ease}
.source-link{display:flex;align-items:center;justify-content:space-between;width:100%;min-height:38px;padding:0 12px;border-radius:inherit}
.source-link span{gap:8px}.source-link svg{color:#4d705d}
.source-link small,.pager{color:#60746a;font-size:12.5px;font-weight:400;font-variant-numeric:tabular-nums;white-space:nowrap}
.pager{position:absolute;right:40px;display:flex;align-items:center;gap:2px}
.pager::after{content:'';height:14px;width:1px;margin-left:5px;background:#d6e3da}
.pager button{display:grid;place-items:center;height:30px;width:28px;border-radius:6px;color:var(--brand-strong);transition:background-color .14s ease}
.pager button:disabled{color:#b5c4bb;cursor:default}
.pager button:enabled:hover{background:#dfeee4}
.pager svg{width:14px;height:14px;fill:none;stroke:currentColor;stroke-width:1.7;stroke-linecap:round;stroke-linejoin:round}
.activity{--row-height:84px}
.entries{min-height:calc(var(--slots) * var(--row-height))}
.entry{display:grid;grid-template-columns:36px minmax(0,1fr) 62px 86px;gap:14px;align-items:center;padding:0 10px;border-radius:10px;height:var(--row-height);transition:background-color .14s ease}
.entry:hover{background:#f5faf7}
.entry+.entry{border-top:1px solid var(--border-soft)}
.entry:hover,.entry:hover+.entry{border-top-color:transparent}
.flag{display:grid;place-items:center;border-radius:50%;width:36px;height:36px;background:#fff0ec;color:#c24330;box-shadow:inset 0 0 0 1px rgba(194,67,48,.14)}
.flag.ok{background:#e7f7ee;color:#07854c;box-shadow:inset 0 0 0 1px rgba(7,133,76,.14)}
.flag.handled{background:#edf6f1;color:#2b7556;box-shadow:inset 0 0 0 1px rgba(43,117,86,.14)}
.task-name,.point strong{font-size:15px;font-weight:500;color:#1d2e24;transition:color .14s ease}
.message{font-size:13px;color:#627269;gap:9px;margin-top:4px}
.message .fail{color:#57665d;font-weight:400}
.message .success{color:#08783c;font-weight:500}.message .handled{color:#2b7556;font-weight:500}.message span:after{content:'';display:inline-block;width:1px;height:11px;vertical-align:-1px;background:#d7e0da;margin-left:9px}
.entry time{font:500 14px var(--list-data-font);font-variant-numeric:tabular-nums;color:#5a7062;text-align:center}
.viewlog{font-size:13px;font-weight:500;color:#05753d;gap:3px;justify-content:flex-end}
.viewlog svg{width:14px;height:14px;fill:none;stroke:currentColor;stroke-width:1.8;stroke-linecap:round;stroke-linejoin:round;transition:transform .15s ease}
.entry:hover .viewlog svg{transform:translateX(2px)}
.part+.part .source{margin-top:8px}
.quickrow{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));margin:16px -4px -4px;gap:6px}
.quickrow button{flex-direction:column;gap:8px;color:#283c30;font-size:13px;font-weight:500;padding:10px 4px;border-radius:12px;transition:background-color .15s ease,color .15s ease}
.quickrow button:hover{background:#f4f8f5}
.tile{width:44px;height:44px;border-radius:13px;display:grid;place-items:center;transition:transform .16s ease,box-shadow .16s ease}
.quickrow button:hover .tile{transform:translateY(-2px);box-shadow:0 7px 14px -8px rgba(17,56,35,.28)}
.i0{background:#e6f7ec;color:#058347;box-shadow:inset 0 0 0 1px rgba(5,131,71,.12)}
.i1{background:#fff1e7;color:#c75a1c;box-shadow:inset 0 0 0 1px rgba(199,90,28,.12)}
.i2{background:#eaf2fd;color:#3269bb;box-shadow:inset 0 0 0 1px rgba(50,105,187,.12)}
.i3{background:#f2eefc;color:#744ca8;box-shadow:inset 0 0 0 1px rgba(116,76,168,.12)}
.upcoming{flex:1;display:flex;flex-direction:column}
.upcoming .minor{background:#f2f6f3;color:#5c7164;padding:2px 9px;border-radius:999px;font-size:12px}
.times{padding-top:16px;display:grid;gap:6px;align-content:start}
.point{position:relative;display:grid;grid-template-columns:50px 14px minmax(0,1fr);gap:13px;align-items:start;padding:11px 12px;margin:0 -12px;width:calc(100% + 24px);border-radius:12px;border:1px solid transparent;transition:background-color .14s ease,border-color .14s ease}
.point:hover{background:#f6faf7}
.point:first-child{background:#f4fbf6;border-color:#dceddf}
.point:first-child:hover{background:#edf8f0;border-color:#cce7d4}
.point time{font:600 16px/23px var(--list-data-font);font-variant-numeric:tabular-nums;color:#40574a}
.point:first-child time{color:#05783d}
.point small{display:block;color:var(--muted);font-size:13px;margin-top:3px}
.rail{align-self:stretch;position:relative;display:flex;justify-content:center}
.point:not(:last-child) .rail:before{position:absolute;content:'';width:1px;top:16px;bottom:-22px;background:#dce7e0}
.rail i{position:relative;top:7px;width:9px;height:9px;background:#fff;border:2px solid #adc6b7;border-radius:50%}
.point:first-child i{background:#0c9753;border-color:#0c9753;box-shadow:0 0 0 4px #dbf4e6}
.compact-feed{--row-height:74px}.compact-feed .source{margin-top:14px}
@media(max-width:1390px){.activity,.quick,.upcoming{padding-inline:20px}.dashboard{gap:17px}.entry{gap:9px;grid-template-columns:34px minmax(0,1fr) 54px 80px}}


@media(min-width:741px){
 .welcome{display:grid;grid-template-columns:fit-content(82%) minmax(0,1fr);grid-template-rows:100%}
 .greeting h2{overflow-wrap:anywhere}
 /* The left 30% of the artwork is empty mint background. */
 .welcome img{grid-area:1 / 2;width:min(135%,636px)}
}
@media(min-width:741px) and (max-width:1250px){
 .welcome .facts:has(.figure:nth-child(6)) .figure{min-width:66px;padding-inline:7px}
}
@media(max-width:1100px){
 .dashboard{grid-template-columns:minmax(0,1fr)}
 .railcol{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:16px}
 .quickrow{grid-template-columns:repeat(2,minmax(0,1fr));row-gap:10px}
 .figure{min-width:82px;padding-inline:16px}
}
@media(max-width:740px){
 .update{display:none}
 .home{gap:14px}.welcome{height:auto;min-height:196px;border-radius:14px}
 .greeting{padding:16px;max-width:100%}.greeting h2{font-size:21px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:calc(100% - 102px)}
 .hero-meta{gap:6px 10px}.health-lamp{font-size:11.5px;padding:2px 8px 2px 7px}
 .welcome img{width:min(47%,144px);height:48px;top:auto;bottom:96px;right:5px;background:transparent;mask-image:linear-gradient(to right,transparent,#000 29%)}
 .date{font-size:12px}.facts{display:flex;width:100%;margin-top:14px;padding:8px 4px}.figure{min-width:0;flex:1;padding:2px 8px}
 .kpi-dot{width:5px;height:5px}
 .greeting{width:100%}.figure strong{font-size:21px}.figure span{font-size:11.5px}
 .railcol{display:flex}.quickrow{grid-template-columns:repeat(4,minmax(0,1fr));margin-inline:0}.quickrow button{font-size:12.5px;min-width:0}
 .activity,.quick,.upcoming{padding:16px}.toggle button{padding:4px 8px;min-width:60px}
 .activity{--row-height:74px}
 .entry{grid-template-columns:28px minmax(0,1fr) 44px;gap:8px;padding:7px 6px;min-height:var(--row-height);height:auto}
 .flag{width:28px;height:28px}.viewlog{display:none}.task-name,.point strong{font-size:14px}
 .message,.point small{font-size:12.5px}.home .blank{height:auto}
 .message .fail{
   display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2;
   white-space:normal;line-height:1.4;word-break:keep-all;line-break:strict;overflow-wrap:anywhere;
 }
 .point{margin:0 -6px;width:calc(100% + 12px);padding:9px 8px}
}
@media(max-width:420px){
 /* Keep six or seven counters legible and the artwork beside the greeting. */
 .welcome:has(.figure:nth-child(6)) img{bottom:154px}
 .facts:has(.figure:nth-child(6)){flex-wrap:wrap;row-gap:8px}
 .facts:has(.figure:nth-child(6)) .figure{flex-basis:30%;padding-inline:2px}
 .facts:has(.figure:nth-child(7)) .figure{flex-basis:25%}
 .facts:has(.figure:nth-child(6)) .figure::before{display:none}
 .source-link{font-size:13px;padding:0 8px}.source-link span{gap:5px}.source-link small{font-size:12px}
 .pager{right:32px;font-size:12px;gap:0}.pager::after{margin-left:0}
 .pager button{width:26px}
}
@media(max-width:360px){.source-link span svg{display:none}}
</style>

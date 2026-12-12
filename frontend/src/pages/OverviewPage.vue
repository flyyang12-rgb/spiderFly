<script setup>
import { offline } from '../lib/connection.js'
import { computed, ref, watch } from 'vue'
import { formatClock, formatTime, shanghaiDateKey, programStatusLabel } from '../lib/format'
import ProgramTrend from './ProgramTrend.vue'
import { useWorkspaceContext } from '../workspace/context'
import ProgramHistoryDialog from '../features/executions/ProgramHistoryDialog.vue'

const {
  activeExecutions,
  attentionTasks,
  buildingTasks,
  loading,
  navigateTo,
  overview,
  queuedExecutions,
  readyTasks,
  runningExecution,
  tasks,
} = useWorkspaceContext()

const days = ref(7)
const selectedKey = ref('')
const historyProgram = ref(null)
const usage = computed(() => overview.value.program_usage)
const dates = computed(() => usage.value?.dates.slice(-days.value) || [])
const programs = computed(() => (usage.value?.programs || [])
  .map(item => {
    const series = dates.value.map((date, i) => {
      const day = usage.value.dates.length - dates.value.length + i
      return { date, calls: item.counts[day], successes: item.successes[day], completed: item.completed[day],
        failures: item.failures[day], timeouts: item.timeouts[day] }
    })
    const total = field => series.reduce((sum, day) => sum + day[field], 0)
    const successes = total('successes')
    const completed = total('completed')
    const successRate = completed ? (successes / completed * 100).toLocaleString('zh-CN', { maximumFractionDigits: 1 }) : '—'
    return { ...item, series, successes, completed, successRate, calls: total('calls') }
  })
  .filter(item => item.calls > 0)
  .sort((a, b) => b.calls - a.calls || a.name.localeCompare(b.name, 'zh-CN') || a.key.localeCompare(b.key)))
const ranking = computed(() => programs.value.slice(0, 5))
const single = computed(() => programs.value.length === 1 ? programs.value[0] : null)
const selected = computed(() => single.value || programs.value.find(item => item.key === selectedKey.value))
const totalCalls = computed(() => programs.value.reduce((sum, item) => sum + item.calls, 0))
const trend = computed(() => selected.value?.series || dates.value.map((date, i) => {
  const day = { date, calls: 0, successes: 0, completed: 0, failures: 0, timeouts: 0 }
  for (const item of programs.value) {
    for (const key of ['calls', 'successes', 'completed', 'failures', 'timeouts']) day[key] += item.series[i][key]
  }
  return day
}))
const lastRun = computed(() => {
  const stamp = single.value?.last_started_at
  if (!stamp) return '—'
  const date = shanghaiDateKey(stamp)
  return (date === dates.value.at(-1) ? '' : date.slice(5).replace('-', '/') + ' ') + formatTime(stamp).split(' ').at(-1)
})

function chooseProgram(key) {
  selectedKey.value = selectedKey.value === key ? '' : key
}

function openHistory(date) {
  if (offline.value) return
  historyProgram.value = { key: selected.value?.key || 'all', name: selected.value?.name || '全部程序',
    dateFrom: date || dates.value[0], dateTo: date || dates.value.at(-1) }
}

watch(ranking, items => {
  if (!items.some(item => item.key === selectedKey.value)) selectedKey.value = ''
})
</script>

<template>
  <section class="view-stack overview-page">
    <div class="metric-grid overview-metrics">
      <article class="metric-card">
        <span>任务总数</span><strong>{{ tasks.length }}</strong
        ><small>{{ tasks.filter((item) => item.enabled).length }} 个已启用</small>
      </article>
      <article class="metric-card">
        <span>环境就绪</span><strong>{{ readyTasks.length }}</strong
        ><small v-if="buildingTasks.length">{{ buildingTasks.length }} 个准备中</small>
      </article>
      <article class="metric-card featured">
        <span>运行队列</span
        ><strong :class="{ 'queue-text': activeExecutions.length }">{{ activeExecutions.length }}</strong
        ><small>{{
          runningExecution ? '1 个运行，' + queuedExecutions.length + ' 个等待' : queuedExecutions.length ? queuedExecutions.length + ' 个等待' : '暂无运行'
        }}</small>
      </article>
    </div>

    <div v-if="attentionTasks.length" class="notice warning">
      <span class="notice-icon">!</span>
      <div>
        <strong>{{ attentionTasks.length }} 个任务最近运行异常</strong>
      </div>
      <button class="button ghost compact" type="button" @click="navigateTo('runtime', 'executions')">
        查看记录
      </button>
    </div>

    <div class="two-column queue-overview">
      <section class="panel overview-panel">
        <header class="panel-heading">
          <div><h2>程序调用排名</h2></div>
          <span class="period-caption">近 {{ days }} 天 · {{ single ? '1 个程序' : '前 5 名' }}</span>
        </header>
        <div v-if="single" class="single-program">
          <div class="single-heading">
            <span class="single-rank">1</span>
            <strong :title="single.name">{{ single.name }}</strong>
          </div>
          <div class="single-stats">
            <div><span>累计调用</span><strong>{{ single.calls.toLocaleString() }}</strong> 次</div>
            <div :title="'成功 ' + single.successes + ' 次 / 已结束 ' + single.completed + ' 次（含失败、超时、取消）'">
              <span>成功率</span><strong>{{ single.successRate }}</strong><template v-if="single.completed"> %</template>
            </div>
          </div>
          <div class="single-footer">
            <span :title="formatTime(single.last_started_at)">最近运行
              <i class="status-dot" :class="single.last_status"></i>
              <b>{{ programStatusLabel(single.last_status) }}</b> {{ lastRun }}
            </span>
            <button type="button" class="history-link" :disabled="offline" @click="openHistory()">查看运行记录<span aria-hidden="true">›</span></button>
          </div>
        </div>
        <div v-else-if="ranking.length" class="ranking-content">
          <div class="ranking-summary">
            <span>累计调用 <strong>{{ totalCalls.toLocaleString() }}</strong> 次</span>
            <span>{{ programs.length }} 个程序</span>
          </div>
          <ol class="program-ranking">
            <li v-for="(item, index) in ranking" :key="item.key">
              <button type="button" :class="{ selected: selectedKey === item.key }"
                :aria-pressed="selectedKey === item.key" :title="item.name + '，点击查看调用趋势'"
                @click="chooseProgram(item.key)">
                <span class="rank-number" :class="{ first: index === 0 }">{{ index + 1 }}</span>
                <span class="rank-detail">
                  <span class="rank-label"><span class="program-name">{{ item.name }}</span>
                    <span class="program-values">
                      <span class="success-rate" :title="'成功 ' + item.successes + ' 次 / 已结束 ' + item.completed + ' 次（含失败、超时、取消）'">成功率 <b>{{ item.successRate }}{{ item.completed ? '%' : '' }}</b></span>
                      <span class="call-count"><strong>{{ item.calls.toLocaleString() }}</strong><small>次</small></span>
                    </span>
                  </span>
                  <span class="rank-track"><span :style="{ width: item.calls / ranking[0].calls * 100 + '%' }"></span></span>
                </span>
              </button>
            </li>
          </ol>
          <p class="ranking-hint">点选程序查看右侧趋势</p>
        </div>
        <div v-else class="empty-state compact-empty">
          <strong>{{ usage ? '近 ' + days + ' 天暂无程序调用' : loading ? '正在读取调用统计…' : '调用统计暂时不可用，请刷新页面' }}</strong>
        </div>
      </section>

      <section class="panel overview-panel">
        <header class="panel-heading">
          <div><h2>调用趋势</h2></div>
          <div class="period-switch" role="group" aria-label="统计时间范围">
            <button
              v-for="period in [7, 30]" :key="period" type="button"
              :aria-pressed="days === period" :class="{ active: days === period }" @click="days = period">
              近 {{ period }} 天
            </button>
          </div>
        </header>
        <div v-if="usage && totalCalls" class="trend-content">
          <div v-if="!single" class="trend-summary">
            <div class="trend-program"><span class="chart-dot"></span><strong :title="selected?.name">{{ selected?.name || '全部程序' }}</strong>
              <button v-if="selected" class="clear-program" type="button" aria-label="查看全部" title="查看全部程序" @click="selectedKey = ''">×</button>
            </div>
            <button type="button" class="history-link" :disabled="offline" @click="openHistory()">查看运行记录<span aria-hidden="true">›</span></button>
          </div>
          <div class="today-summary">
            <span>今日调用 <strong>{{ trend.at(-1).calls.toLocaleString() }}</strong> 次</span>
            <span class="as-of" title="按北京时间统计主控和 Agent 的实际开始次数，虚线表示今天仍在累计">截至 {{ formatClock(usage.as_of) }}</span>
          </div>
          <ProgramTrend :key="(selected?.key || 'all') + days" :series="trend" :name="selected?.name || '全部程序'" @open="openHistory" />
        </div>
        <div v-else class="empty-state compact-empty"><strong>{{ usage ? '近 ' + days + ' 天暂无程序调用' : loading ? '正在读取调用统计…' : '调用统计暂时不可用，请刷新页面' }}</strong></div>
      </section>
    </div>
    <ProgramHistoryDialog v-if="historyProgram" :program="historyProgram" @close="historyProgram = null" />
  </section>
</template>

<style scoped>
.overview-page { gap: 20px; }
.overview-metrics { grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 16px; }
.overview-metrics .metric-card { display: flex; min-height: 124px; flex-direction: column; align-items: flex-start; gap: 4px; padding: 18px 20px; }
.overview-metrics .metric-card > span { color: var(--muted); font-size: 14px; }
.overview-metrics .metric-card > strong { margin: 0; font-size: 32px; font-weight: 500; line-height: 1.3; font-variant-numeric: tabular-nums; }
.overview-metrics .metric-card small { line-height: 20px; }
.queue-overview { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 20px; align-items: stretch; }
.overview-panel .panel-heading { min-height: 64px; padding: 12px 20px; }
.overview-panel .panel-heading h2 { font-size: 18px; font-weight: 600; }
.overview-panel { min-width: 0; display: flex; flex-direction: column; }
.single-program { display: flex; flex: 1; flex-direction: column; margin: 18px; border: 1px solid var(--border); border-radius: 8px; overflow: hidden; }
.single-heading { display: flex; align-items: center; gap: 10px; padding: 14px 16px; border-bottom: 1px solid var(--border-soft); background: #f1f9f4; }
.single-heading strong { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--ink); font-size: 15px; font-weight: 600; }
.single-rank { display: grid; place-items: center; flex: 0 0 24px; height: 24px; border-radius: 6px; color: var(--brand-strong); background: #d2eddb; font-size: 14px; font-weight: 600; }
.single-stats { flex: 1; display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); align-items: center; padding: 16px 0; }
.single-stats > div { padding: 0 8px 0 clamp(16px, 2.2vw, 36px); color: var(--muted); font-size: 13px; overflow-wrap: anywhere; }
.single-stats > div + div { border-left: 1px solid var(--border); }
.single-stats span { display: block; margin-bottom: 4px; }
.single-stats strong, .today-summary strong { font: 600 30px/1.35 "Segoe UI", sans-serif; font-variant-numeric: tabular-nums; color: var(--ink); }
.single-footer { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 4px 8px; padding: 8px 16px; border-top: 1px solid var(--border-soft); color: var(--muted); font-size: 12px; }
.single-footer .status-dot { margin: 0 3px 1px 8px; width: 7px; height: 7px; }
.single-footer b { color: var(--ink); font-weight: 500; }
.history-link { display: inline-flex; align-items: center; gap: 6px; min-height: 30px; padding: 0; border: 0; background: transparent; color: var(--brand-strong); font-size: 13px; cursor: pointer; }
.history-link span { font: 20px/1 Arial, sans-serif; }
.history-link:enabled:hover { text-decoration: underline; }
.history-link:disabled { opacity: .55; cursor: default; }
.period-caption { color: var(--muted); font-size: 13px; }
.ranking-content { padding: 20px; }
.trend-content { display: flex; flex: 1; flex-direction: column; gap: 8px; padding: 14px 18px 16px; }
.today-summary { display: flex; justify-content: space-between; align-items: center; gap: 8px; color: var(--muted); font-size: 13px; }
.today-summary strong { margin-left: 4px; font-size: 22px; }
.as-of::before { content: ''; display: inline-block; width: 20px; margin: 0 7px 4px 0; border-top: 2px dashed var(--brand); }
.ranking-summary { display: flex; justify-content: space-between; gap: 12px; color: var(--muted); font-size: 13px; }
.ranking-summary strong { color: var(--ink); font-size: 18px; font-weight: 600; font-variant-numeric: tabular-nums; }
.program-ranking { display: grid; grid-template-columns: minmax(0, 1fr); gap: 4px; margin: 14px -8px 0; padding: 0; list-style: none; }
.program-ranking li { min-width: 0; }
.program-ranking button { display: flex; align-items: center; gap: 12px; width: 100%; min-height: 52px; padding: 8px; border: 1px solid transparent; border-radius: 8px; background: transparent; text-align: left; cursor: pointer; }
.program-ranking button:hover { background: var(--surface-subtle); }
.program-ranking button.selected { border-color: #b5d6c0; background: var(--brand-soft); }
.rank-number { flex: 0 0 24px; color: var(--muted); text-align: center; font-size: 15px; font-variant-numeric: tabular-nums; }
.rank-number.first { color: var(--brand-strong); font-weight: 600; }
.rank-detail { display: grid; flex: 1; min-width: 0; gap: 9px; }
.rank-label { display: flex; min-width: 0; align-items: baseline; justify-content: space-between; gap: 16px; }
.program-name { min-width: 0; flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 14px; }
.program-values { display: flex; flex-shrink: 0; align-items: baseline; gap: 14px; }
.success-rate { color: var(--muted); font-size: 12px; white-space: nowrap; }
.success-rate b { color: var(--text); font-weight: 500; font-variant-numeric: tabular-nums; }
.call-count { display: flex; flex-shrink: 0; gap: 5px; align-items: baseline; }
.call-count strong { font-size: 15px; font-weight: 600; font-variant-numeric: tabular-nums; }
.call-count small { color: var(--muted); font-size: 12px; }
.rank-track { display: block; height: 5px; overflow: hidden; border-radius: 3px; background: var(--border-soft); }
.rank-track > span { display: block; height: 100%; border-radius: inherit; background: #8bbf9e; }
.program-ranking li:first-child .rank-track > span, .program-ranking .selected .rank-track > span { background: var(--brand); }
.ranking-hint { margin: 14px 0 0; color: var(--muted); font-size: 12px; }
.period-switch { display: flex; gap: 2px; padding: 3px; border-radius: 8px; background: var(--surface-subtle); }
.period-switch button { min-height: 30px; padding: 3px 10px; border: 1px solid transparent; border-radius: 6px; color: var(--muted); background: transparent; font-size: 13px; cursor: pointer; }
.period-switch button.active { border-color: var(--border); color: var(--brand-strong); background: var(--surface); }
.period-switch button:hover { color: var(--brand-strong); }
.trend-summary { display: flex; min-height: 32px; align-items: center; justify-content: space-between; gap: 16px; }
.trend-program { display: flex; flex: 1; min-width: 0; gap: 8px; align-items: center; }
.trend-program > strong { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 14px; font-weight: 500; }
.clear-program { display: grid; flex-shrink: 0; place-items: center; width: 24px; height: 24px; padding: 0; border: 0; border-radius: 6px; background: transparent; color: var(--muted); font-size: 18px; cursor: pointer; }
.clear-program:hover { color: var(--text); background: var(--surface-subtle); }
.chart-dot { flex: 0 0 7px; width: 7px; height: 7px; border-radius: 50%; background: var(--brand); }
.overview-panel .compact-empty { flex: 1; min-height: 240px; }
.overview-panel .compact-empty strong { color: var(--muted); font-size: 14px; font-weight: 400; }
@media (max-width: 1100px) { .queue-overview { grid-template-columns: minmax(0, 1fr); } .overview-panel .compact-empty { height: auto; min-height: 180px; } }

@media (max-width: 720px) {
  .overview-metrics { grid-template-columns: 1fr; gap: 12px; }
  .overview-metrics .metric-card { min-height: 112px; padding: 16px 18px; }
  .overview-panel .panel-heading { gap: 4px; padding: 12px 16px; }
  .overview-panel .panel-heading h2 { font-size: 16px; }
  .ranking-content, .trend-content { padding: 16px; }
  .period-switch button { padding: 3px 8px; }
  .program-values { gap: 8px; }
  .trend-summary { gap: 10px; }
  .single-program { margin: 12px; }
  .single-footer { padding: 8px; }
  .single-footer .status-dot { margin-left: 2px; }
  .history-link { gap: 3px; font-size: 12px; }
  .single-stats strong { font-size: 25px; }
}
</style>

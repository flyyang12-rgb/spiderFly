<script setup>
import { computed, ref, watch } from 'vue'
import { offline } from '../../lib/connection.js'
import WorkspaceIcon from '../../components/WorkspaceIcon.vue'
import HarnessIcon from './HarnessIcon.vue'
import AutomationDialogs from './AutomationDialogs.vue'
import DesktopSetup from './DesktopSetup.vue'
import { useAutomationRows } from '../../workspace/useToday'
import { tableLabel } from '../../lib/format'
import { entryTime } from '../../lib/today'
import { timeText } from './watches'
import './automations.css'

const data = useAutomationRows()
const { rows, today, cloud, local } = data
const { snapshot, error, refreshing, refresh } = local
const { watches, connected, personalDesktop, personalError, readingDesktop, error: watchError, loaded, load,
  setupMode, configuring, setupDownloaded } = cloud
const sources = [{ id: 'all', name: '全部' }, { id: 'yingdao', name: '影刀' }, { id: 'codex', name: 'Codex' }]
const periods = ['全部周期', '每日', '每周', '每月', '不定时']
const software = ref('all'), frequency = ref('全部周期'), errorsOnly = ref(false), search = ref(''), ascending = ref(true)
const dialogs = ref(null)
const codexStatus = computed(() => snapshot.value?.sources.find(s => s.id === 'codex'))
const windows = /^win/i.test(navigator.userAgentData?.platform || navigator.platform)
const showSetup = computed(() => windows && setupMode.value === 'first' && !watchError.value && software.value !== 'codex')
const codexMessage = computed(() => {
  if ((personalDesktop.value || showSetup.value) && software.value === 'all' && /Agent|本机任务读取器/.test(error.value)) return ''
  if (error.value) return error.value
  const info = codexStatus.value
  if (info?.status === 'unavailable') return info.message
  if (software.value !== 'codex') return ''
  if (info?.installation === 'not_installed') return '当前电脑未安装 Codex'
  if (info?.coverage === 'local_only') return info.coverage_message
  return ''
})
const exception = r => r.today.issue
watch([() => today.intent, dialogs], ([intent, actions]) => {
  if (!actions || intent?.target !== 'local-automations') return
  if (intent.action === 'create') actions.edit()
  else {
    software.value = 'all'
    search.value = ''
    setPeriod('全部周期')
    errorsOnly.value = intent.action === 'issues'
  }
  today.intent = null
})
const relevant = computed(() => rows.value.filter(r => software.value === 'all' || r.source === software.value))
const failed = computed(() => relevant.value.filter(exception))
const personalUnavailable = computed(() => software.value !== 'codex' && !!personalError.value)
const visible = computed(() => {
  const query = search.value.trim().toLowerCase()
  return (errorsOnly.value ? failed.value : relevant.value).filter(row =>
    (errorsOnly.value || frequency.value === '全部周期' || row.periods.includes(frequency.value)) &&
    [row.name,...row.tables].some(text => text.toLowerCase().includes(query))).sort((a,b) => {
      if (!a.clock || !b.clock) return Number(!!b.clock) - Number(!!a.clock)
      return (ascending.value ? 1 : -1) * a.clock.localeCompare(b.clock)
    })
})
function setPeriod(value) {
  frequency.value = value
  errorsOnly.value = false
}
function showCreated() {
  setPeriod('全部周期')
  software.value = 'yingdao'
  search.value = ''
}
</script>

<template>
  <section class="my-automations" aria-label="我的自动化">
    <div class="center-header">
      <nav class="center-tabs" aria-label="任务来源">
        <button v-for="s in sources" :key="s.id" :class="{ active: software === s.id }" :aria-pressed="software === s.id"
          @click="software=s.id">{{ s.name }} <span>{{ s.id === 'all' ? rows.length : rows.filter(r=>r.source===s.id).length }}</span></button>
      </nav>
      <div class="center-actions">
        <button class="center-icon" aria-label="刷新" title="刷新列表" :disabled="offline || refreshing || readingDesktop" @click="refresh(true);load()">
          <WorkspaceIcon name="refresh" />
        </button>
        <button class="center-icon" aria-label="自动化设置" title="自动化设置" @click="dialogs.settings()">
          <WorkspaceIcon name="settings" />
        </button>
        <button class="button primary compact" :disabled="offline" @click="dialogs.edit()"><WorkspaceIcon name="add" />新增关注</button>
      </div>
    </div>
    <div class="auto-toolbar">
      <div class="auto-periods" aria-label="执行周期">
        <button v-for="p in periods" :key="p" :aria-pressed="!errorsOnly && frequency === p" @click="setPeriod(p)">{{ p }}</button>
        <button class="auto-fail" :aria-pressed="errorsOnly" title="今天最近一次运行异常，跨周期查看" @click="errorsOnly=!errorsOnly">今日异常 <b>{{ personalUnavailable && !failed.length ? '—' : failed.length }}</b></button>
      </div>
      <label class="center-query">
        <WorkspaceIcon name="search" />
        <input v-model="search" type="search" placeholder="搜索应用名称或表名" aria-label="搜索应用名称">
      </label>
    </div>
    <p v-if="software!=='codex' && watchError" class="auto-note" role="alert">{{ watchError }}</p>
    <p v-else-if="software!=='codex' && loaded && !connected && watches.some(w=>w.origin!=='personal')" class="auto-note">云触发器尚未连接，关注已保留。<button @click="dialogs.settings()">去连接</button></p>
    <p v-if="personalUnavailable" class="auto-note" role="status" :title="personalError">{{ software==='yingdao' || personalDesktop ? personalError : '个人触发器暂不可用' }}</p>
    <p v-if="software!=='yingdao' && codexMessage" class="auto-note">{{ codexMessage }}</p>
    <div v-if="showSetup" class="auto-table setup-panel">
      <DesktopSetup :configuring="configuring" @download="setupDownloaded"/>
    </div>
    <div v-if="!showSetup || relevant.length || search.trim() || errorsOnly || frequency !== '全部周期'" class="auto-table">
      <div class="auto-line auto-labels">
        <button @click="ascending=!ascending" :aria-label="ascending?'计划运行时间，升序':'计划运行时间，降序'">定时计划 {{ ascending ? '↑' : '↓' }}</button>
        <span>应用名称</span><span>今日运行</span><span>关联数据表</span><span class="trigger-heading">触发器</span><span>操作</span>
      </div>
      <article v-for="row in visible" :key="row.key" class="auto-line auto-row" :class="{abnormal:row.today.issue}" :aria-label="row.name">
        <time :datetime="row.clock || undefined" :title="row.time ? '最近运行 ' + timeText(row.time,true) : row.schedule">{{ row.schedule }}</time>
        <button class="auto-title" :title="row.name" @click="dialogs.open(row.key)">
          <HarnessIcon :family="row.source"/><span>{{ row.name }}</span>
        </button>
        <button class="auto-status" :title="row.state.hint || '查看运行记录'" @click="dialogs.open(row.key)">
          <span v-if="row.today.time">{{ entryTime(row.today) }}</span>
          <span class="run-badge" :class="row.today.time ? row.state.kind : 'neutral'">{{ row.today.label }}</span>
          <small v-if="row.disabled && row.today.time">已停用</small>
        </button>
        <span class="auto-tables" :title="row.tables.join('、')">{{ tableLabel(row.tables) || '—' }}</span>
        <span class="auto-trigger">
          <small v-if="row.watch" class="trigger-tag" :class="{ personal:row.watch.origin==='personal' }">{{ row.triggerLabel }}</small>
          <span v-else class="no-trigger">—</span>
        </span>
        <div class="auto-operation">
          <button v-if="row.watch && row.today.time && row.state.kind==='failed'" class="row-action accent" :disabled="dialogs?.copying" @click="dialogs.openFailure(row)">
            <WorkspaceIcon name="copy" />{{ row.link.url ? '复制并打开' : '复制异常' }}
          </button>
          <a v-else-if="row.link.url" class="row-action" :href="row.link.url" :target="row.link.external ? '_blank' : undefined" rel="noopener noreferrer">
            <WorkspaceIcon :name="row.watch ? 'folder' : 'chat'" />{{ row.watch ? '打开项目' : '打开对话' }}
          </a>
          <button v-else-if="row.watch" type="button" class="row-action accent bind-project" aria-haspopup="dialog" @click="dialogs.edit(row.watch)">
            <WorkspaceIcon name="link" />绑定项目
          </button>
          <span v-else :title="row.link.hint">{{ row.link.label }}</span>
        </div>
      </article>
      <div v-if="!visible.length && !personalUnavailable" class="auto-empty">
        <template v-if="(!loaded && software!=='codex') || (!snapshot && !error && software!=='yingdao')">正在读取任务…</template>
        <template v-else-if="search.trim()">没有匹配的应用</template>
        <template v-else-if="errorsOnly">暂无异常记录</template>
        <template v-else-if="frequency !== '全部周期'">该周期暂无任务</template>
        <template v-else-if="software==='codex'">暂无 Codex 定时任务</template>
        <template v-else-if="software==='yingdao'">暂无个人触发器或已关注的云应用</template>
        <template v-else>还没有关注的应用<button @click="dialogs.edit()">新增关注</button></template>
      </div>
    </div>
    <p v-if="visible.length" class="table-summary">共 {{ visible.length }} 项</p>
  </section>
  <AutomationDialogs ref="dialogs" :sources="data" @created="showCreated" />
</template>

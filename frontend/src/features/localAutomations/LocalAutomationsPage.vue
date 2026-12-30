<script setup>
import { useLocalT3 } from '../../lib/localT3'
import { computed, ref, watch } from 'vue'
import { offline } from '../../lib/connection.js'
import WorkspaceIcon from '../../components/WorkspaceIcon.vue'
import HarnessIcon from './HarnessIcon.vue'
import AutomationDialogs from './AutomationDialogs.vue'
import DesktopSetup from './DesktopSetup.vue'
import { useAutomationRows } from '../../workspace/useToday'
import PlanToolbar from '../../components/PlanToolbar.vue'
import PlanTable from '../../components/PlanTable.vue'
import PlanRunBadge from '../../components/PlanRunBadge.vue'
import PlanTableNames from '../../components/PlanTableNames.vue'
import { entryTime } from '../../lib/today'
import { timeText } from './watches'
import { useWorkspaceContext } from '../../workspace/context'
import './automations.css'

const { showToast } = useWorkspaceContext()
const { openProject } = useLocalT3(showToast)
const data = useAutomationRows()
const { rows, today, cloud } = data
const { watches, connected, personalDesktop, personalError, readingDesktop, error: watchError, loaded, load,
  setupMode, configuring, setupDownloaded, refreshPlans, refreshingPlans } = cloud
const origins = [{ id: 'all', name: '全部' }, { id: 'cloud', name: '云触发器' }, { id: 'personal', name: '个人触发器' }]
const periods = ['全部周期', '每日', '每周', '每月', '不定时'].map(name => [name, name])
const origin = ref('all'), frequency = ref('全部周期'), errorsOnly = ref(false), search = ref(''), ascending = ref(true)
const page = ref(1)
const dialogs = ref(null)
const windows = /^win/i.test(navigator.userAgentData?.platform || navigator.platform)
const showSetup = computed(() => windows && setupMode.value === 'first' && !watchError.value && origin.value !== 'cloud')
const matchesOrigin = (row, id) => id === 'all' || (id === 'personal' ? row.watch?.origin === 'personal' : row.watch?.origin !== 'personal')
const tabs = computed(() => origins.map(({ id, name }) => [id, name, rows.value.filter(r => matchesOrigin(r, id)).length]))
const exception = r => r.today.issue
watch([() => today.intent, dialogs, loaded], ([intent, actions]) => {
  if (!actions || intent?.target !== 'local-automations') return
  if (intent.action?.kind === 'notice') {
    if (!loaded.value) return
    const row = rows.value.find(r => r.key === intent.action.key &&
      r.watch.latest?.notice_id === intent.action.notice && r.today.issue)
    if (row) actions.open(row.key, intent.action.job)
    else showToast('info', '这条运行提醒已更新，请查看最新状态')
  } else if (intent.action === 'create') actions.edit()
  else {
    page.value = 1
    origin.value = 'all'
    search.value = ''
    setPeriod('全部周期')
    errorsOnly.value = intent.action === 'issues'
  }
  today.intent = null
})
const relevant = computed(() => rows.value.filter(r => matchesOrigin(r, origin.value)))
const failed = computed(() => relevant.value.filter(exception))
const personalUnavailable = computed(() => origin.value !== 'cloud' && !!personalError.value)
const visible = computed(() => {
  const query = search.value.trim().toLowerCase()
  return (errorsOnly.value ? failed.value : relevant.value).filter(row =>
    (errorsOnly.value || frequency.value === '全部周期' || row.periods.includes(frequency.value)) &&
    [row.name, ...row.tables].some(text => text.toLowerCase().includes(query))).sort((a, b) => {
      if (!a.clock || !b.clock) return Number(!!b.clock) - Number(!!a.clock)
      return (ascending.value ? 1 : -1) * a.clock.localeCompare(b.clock)
    })
})
watch([origin, frequency, errorsOnly, search, ascending], () => { page.value = 1 })
function setPeriod(value) {
  frequency.value = value
  errorsOnly.value = false
}
function showCreated() {
  page.value = 1
  setPeriod('全部周期')
  origin.value = 'all'
  search.value = ''
}
</script>

<template>
  <section class="my-automations" aria-label="影刀看板">
    <PlanToolbar v-model:tab="origin" v-model:query="search" :tabs="tabs" tab-label="触发器来源"
      :periods="periods" :period="frequency" :errors-only="errorsOnly"
      :issue-count="personalUnavailable && !failed.length ? undefined : failed.length"
      placeholder="搜索应用名称或表名" :refreshing="readingDesktop || (origin !== 'personal' && refreshingPlans)"
      @period="setPeriod" @issues="errorsOnly = !errorsOnly" @refresh="origin === 'personal' ? load() : refreshPlans(showToast)">
      <button class="center-icon" type="button" aria-label="自动化设置" title="自动化设置" @click="dialogs.settings()">
        <WorkspaceIcon name="settings" />设置
      </button>
      <button class="button primary compact" type="button" :disabled="offline" @click="dialogs.edit()"><WorkspaceIcon name="add" />新增关注</button>
    </PlanToolbar>
    <p v-if="origin !== 'personal' && refreshingPlans" class="auto-note" role="status">正在从影刀获取最新云计划…</p>
    <p v-if="origin !== 'personal' && watchError" class="auto-note" role="alert">{{ watchError }}</p>
    <p v-else-if="origin !== 'personal' && loaded && !connected && watches.some(w => w.origin !== 'personal')" class="auto-note">云触发器尚未连接，关注已保留。<button @click="dialogs.settings()">去连接</button></p>
    <p v-if="personalUnavailable" class="auto-note" role="status" :title="personalError">{{ origin === 'personal' || personalDesktop ? personalError : '个人触发器暂不可用' }}</p>
    <div v-if="showSetup" class="panel setup-panel">
      <DesktopSetup :configuring="configuring" @download="setupDownloaded"/>
    </div>
    <PlanTable v-if="!showSetup || relevant.length || search.trim() || errorsOnly || frequency !== '全部周期'"
      v-model:page="page" v-model:ascending="ascending" :rows="visible"
      label="影刀看板" name-label="应用名称" machine-label="调度机器">
      <template #default="{ rows: pageRows }">
        <tr v-for="row in pageRows" :key="row.key" class="auto-line auto-row"
          :class="{ abnormal: row.today.issue }" :aria-label="row.name">
          <td class="trigger-cell"><time :datetime="row.clock || undefined" :title="row.time ? '最近运行 ' + timeText(row.time, true) : row.schedule">{{ row.schedule }}</time></td>
          <th scope="row" class="task-name-cell">
            <button class="auto-title" :title="row.name" @click="dialogs.open(row.key)">
              <HarnessIcon :family="row.source"/><span>{{ row.name }}</span>
            </button>
          </th>
          <td class="plan-time">
            <button class="auto-status" :title="row.today.resolved ? (row.today.label + (row.today.resolved.note ? '：' + row.today.resolved.note : '')) : row.today.recovered ? row.today.label : (row.today.hint || '查看运行记录')" @click="dialogs.open(row.key)">
              <PlanRunBadge :entry="row.today" />
              <time v-if="row.today.time" class="status-time">{{ entryTime(row.today) }}</time>
            </button>
          </td>
          <td class="program-cell">
            <PlanTableNames :tables="row.tables" @open="dialogs.open(row.key)" />
          </td>
          <td class="host-cell"><span class="auto-machine" :title="row.machine || row.triggerLabel">{{ row.machine || '—' }}</span></td>
          <td class="enabled-cell">
            <span v-if="row.planEnabled == null" class="plan-unknown" title="未获取到计划启用状态">—</span>
            <span v-else class="trigger-state" :class="{ enabled: row.planEnabled }" title="启停由影刀管理">
              {{ row.planEnabled ? '已启用' : '已停用' }}
            </span>
          </td>
          <td class="actions-cell">
            <div class="auto-operation">
              <button v-if="row.watch && row.today.issue" type="button" class="row-action" @click="dialogs.open(row.key, row.today.job || '')">
                <WorkspaceIcon name="tasks" />查看日志
              </button>
              <a v-else-if="row.link.url" class="row-action" :href="row.link.url" @click="openProject($event, row.watch?.project)" :target="row.link.external ? '_blank' : undefined" rel="noopener noreferrer">
                <WorkspaceIcon name="folder" />打开项目
              </a>
              <button v-else-if="row.watch" type="button" class="row-action bind-project" aria-haspopup="dialog" @click="dialogs.edit(row.watch)">
                <WorkspaceIcon name="link" />绑定项目
              </button>
            </div>
          </td>
        </tr>
      </template>
      <template #empty>
        <div v-if="!personalUnavailable" class="auto-empty">
          <template v-if="!loaded">正在读取任务…</template>
          <template v-else-if="search.trim()">没有匹配的应用</template>
          <template v-else-if="errorsOnly">暂无异常记录</template>
          <template v-else-if="frequency !== '全部周期'">该周期暂无任务</template>
          <template v-else-if="origin === 'personal'">暂无个人触发器</template>
          <template v-else>还没有关注的应用<button @click="dialogs.edit()">新增关注</button></template>
        </div>
      </template>
    </PlanTable>
  </section>
  <AutomationDialogs ref="dialogs" :sources="data" @created="showCreated" />
</template>

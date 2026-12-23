<script setup>
import { ref, watch } from 'vue'
import { provideToday } from './workspace/useToday'
import TodayPage from './pages/TodayPage.vue'
import { offline } from './lib/connection.js'
import { useWorkspace } from './workspace/useWorkspace'
import AiAssistant from './AiAssistant.vue'
import MaintenanceNotices from './MaintenanceNotices.vue'
import LoginPage from './features/auth/LoginPage.vue'
import TaskCenterPage from './features/taskCenter/TaskCenterPage.vue'
import RunHistoryPage from './features/executions/RunHistoryPage.vue'
import ServiceSettingsPage from './features/settings/ServiceSettingsPage.vue'
import EgoProfilesPanel from './features/settings/EgoProfilesPanel.vue'
import HostsPage from './features/hosts/HostsPage.vue'
import LocalAutomationsPage from './features/localAutomations/LocalAutomationsPage.vue'
import TaskEditor from './features/tasks/TaskEditor.vue'
import ExecutionDetail from './features/executions/ExecutionDetail.vue'
import StopExecutionDialog from './features/executions/StopExecutionDialog.vue'
import DeleteTaskDialog from './features/tasks/DeleteTaskDialog.vue'
import MemberEditor from './features/members/MemberEditor.vue'
import DeleteMemberDialog from './features/members/DeleteMemberDialog.vue'
import PasswordDialog from './features/auth/PasswordDialog.vue'
import ConnectionNotice from './components/ConnectionNotice.vue'
import ToastNotice from './components/ToastNotice.vue'

const {
  activeExecutions,
  aiOpen,
  aiTaskId,
  authChecking,
  canChangePassword,
  changePasswordOpen,
  deletingTask,
  deletingUser,
  detail,
  editingUser,
  handleSessionExpired,
  isAdmin,
  isSuperAdmin,
  loading,
  loadAll,
  logout,
  managementTab,
  managementTabs,
  me,
  navItems,
  navigateTo,
  openAi,
  openExecution,
  pageTitle,
  prepareAiDraft,
  remoteRunTarget,
  roleLabel,
  runningExecution,
  runRevision,
  showToast,
  stoppingExecution,
  taskModalOpen,
  tasks,
  toast,
  users,
  view,
} = useWorkspace()

const today = provideToday({ me, view, tasks, runRevision, handleSessionExpired, navigateTo })
// Unsent text lives only for this signed-in session, including when the assistant is closed.
const aiInputs = ref(new Map())
watch(me, () => { aiInputs.value = new Map() }, { flush: 'sync' })

const initialRemoteRun = Number(new URLSearchParams(window.location.search).get('remote_run'))
let pendingRemoteRun = Number.isInteger(initialRemoteRun) && initialRemoteRun > 0 ? initialRemoteRun : null
const navIcons = {
  'local-automations': 'M4 5h16v14H4z M8 3v4 M16 3v4 M4 10h16 M9 14l2 2 4-4',
  overview: 'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
  tasks: 'M8 5h13 M8 12h13 M8 19h13 M3 5h.01 M3 12h.01 M3 19h.01',
  runtime: 'M9 5l10 7-10 7z M4 5v14',
  'ego-profiles': 'M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8z M4 20a8 8 0 0 1 16 0',
  services: 'M4 7h16 M4 17h16 M8 4v6 M16 14v6',
  management: 'M4 7h16 M4 17h16 M8 4v6 M16 14v6',
}
watch(me, (user) => {
  if (!user || !pendingRemoteRun) return
  const target = pendingRemoteRun
  pendingRemoteRun = null
  if (isAdmin.value) {
    remoteRunTarget.value = target
    view.value = 'management'
    managementTab.value = 'hosts'
  } else {
    clearRemoteRunTarget()
    if (view.value === 'management') view.value = 'overview'
  }
})

function openRemoteRun(id) {
  detail.value = null
  remoteRunTarget.value = id
}

function clearRemoteRunTarget() {
  remoteRunTarget.value = null
  const url = new URL(window.location.href)
  url.searchParams.delete('remote_run')
  window.history.replaceState({}, '', url)
}

function closeRemoteRunDrawer() {
  clearRemoteRunTarget()
  loadAll({ quiet: true, includeAdmin: false })
}

function closeAccountMenu(event) {
  const menu = event.currentTarget.closest('details')
  if (menu) { menu.open = false; menu.querySelector('summary')?.focus() }
}
</script>

<template>
  <div v-if="authChecking" class="auth-screen">
    <div class="auth-loading" role="status">
      <div class="brand-mark large" aria-hidden="true"><span></span><span></span><span></span></div>
      <span class="spinner"></span>
      <strong>正在连接…</strong>
    </div>
  </div>

  <LoginPage v-else-if="!me" />

  <div v-else class="app-shell">
    <aside class="sidebar">
      <div class="brand-block">
        <div class="brand-mark" aria-hidden="true"><span></span><span></span><span></span></div>
        <div><strong>SpiderFly</strong><small>自动化控制台</small></div>
      </div>

      <nav class="sidebar-nav" aria-label="主导航">
        <button
          v-for="item in navItems"
          :key="item.id"
          type="button"
          :aria-label="item.label"
          :title="today.issues[item.id] ? '今日异常 ' + today.issues[item.id] + ' 项' : item.label"
          :aria-describedby="today.issues[item.id] ? item.id + '-issues' : undefined"
          :class="{ active: view === item.id }"
          :aria-current="view === item.id ? 'page' : undefined"
          @click="navigateTo(item.id)"
        >
          <svg class="nav-mark" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path :d="navIcons[item.id]" /></svg>
          <span>{{ item.label }}</span>
          <i v-if="item.id === (isAdmin ? 'management' : 'runtime') && activeExecutions.length">{{ activeExecutions.length }}</i>
          <i v-if="today.issues[item.id]" :id="item.id + '-issues'" class="issue-count"
             title="筛选今日异常" @click.stop="today.go(item.id, 'issues')">
            <span class="sr-only">今日异常</span>{{ today.issues[item.id] }}<span class="sr-only">项</span>
          </i>
        </button>
      </nav>

      <div class="account-card">
        <span class="avatar">{{ (me.display_name || me.username).slice(0, 1) }}</span>
        <div>
          <strong>{{ me.display_name || me.username }}</strong
          ><small>{{ roleLabel(me.role) }}</small>
        </div>
        <span class="account-actions">
          <button
            v-if="canChangePassword"
            type="button"
            aria-label="修改密码"
            title="修改密码"
            @click="changePasswordOpen = true"
           :disabled="offline">
            ✎
          </button>
          <button type="button" aria-label="退出登录" title="退出登录" @click="logout" :disabled="offline">↪</button>
        </span>
      </div>
    </aside>

    <main class="workspace" :class="{ 'management-workspace': view === 'management' }">
      <header class="workspace-header">
        <div>
          <h1>{{ pageTitle }}</h1>
        </div>
        <div class="header-actions">
          <MaintenanceNotices
            :key="me.id"
            :can-manage="isAdmin"
            @open-task="
              (id) => {
                aiTaskId = id
                aiOpen = true
              }
            "
            @open-execution="(id) => { clearRemoteRunTarget(); openExecution({ id }) }"
            @open-remote-run="openRemoteRun"
          />
          <span v-if="view === 'overview' || view === 'runtime' || (view === 'management' && managementTab === 'runtime')" class="live-state" :style="offline ? { visibility: 'hidden' } : null"
            ><i class="status-dot" :class="[runningExecution ? 'running' : 'success', { 'breathing': runningExecution }]"></i
            >{{ runningExecution ? '主控运行中' : '主控空闲' }}</span
          >
          <div id="workspace-tools"></div>
          <details class="mobile-account" @keydown.esc.prevent.stop="closeAccountMenu">
            <summary aria-label="我的账号"><span class="avatar">{{ (me.display_name || me.username).slice(0, 1) }}</span></summary>
            <div class="account-popover">
              <strong>{{ me.display_name || me.username }}</strong><small>{{ roleLabel(me.role) }}</small>
              <button v-if="canChangePassword" type="button" @click="closeAccountMenu($event); changePasswordOpen = true" :disabled="offline">修改密码</button>
              <button type="button" @click="closeAccountMenu($event); logout()" :disabled="offline">退出登录</button>
            </div>
          </details>
        </div>
      </header>

      <div v-if="view === 'management' && isAdmin" class="center-header">
        <nav class="center-tabs management-tabs management-tab-list" aria-label="管理中心功能">
          <button v-for="tab in managementTabs" :key="tab.id" type="button"
            :aria-current="managementTab === tab.id ? 'page' : undefined" @click="managementTab = tab.id">
            {{ tab.label }}
          </button>
        </nav>
        <div id="center-tools"></div>
      </div>

      <div v-if="loading" class="loading-panel" role="status">
        <span class="spinner"></span>正在载入…
      </div>

      <div v-else class="workspace-body">
        <TodayPage v-if="view === 'overview'" :key="me.id" />
        <TaskCenterPage v-else-if="view === 'tasks'" />
        <LocalAutomationsPage v-else-if="view === 'local-automations'" :key="me.id" />

        <RunHistoryPage v-else-if="view === 'runtime' || (view === 'management' && managementTab === 'runtime' && isAdmin)" />

        <EgoProfilesPanel
          v-else-if="(view === 'management' && managementTab === 'ego-profiles' && isAdmin) || (view === 'ego-profiles' && !isAdmin)"
          :key="me.id"
          :toolbar-target="isAdmin ? '#center-tools' : '#workspace-tools'"
        />

        <ServiceSettingsPage v-else-if="view === 'management' && managementTab === 'services' && isAdmin" :key="me.id" @session-expired="handleSessionExpired" />

        <HostsPage v-else-if="view === 'management' && managementTab === 'hosts' && isAdmin" :open-run-id="remoteRunTarget" @run-opened="clearRemoteRunTarget" />
      </div>
    </main>

    <AiAssistant
      v-if="aiOpen && isAdmin"
      :inputs="aiInputs"
      :task-id="aiTaskId"
      @close="aiOpen = false"
      @use-draft="prepareAiDraft"
      @task-created="() => loadAll({ quiet: true })"
      @open-task="() => { aiOpen = false; navigateTo('tasks') }"
      @open-execution="
        (id) => {
          aiOpen = false
          openExecution({ id })
        }
      "
    />

    <TaskEditor v-if="taskModalOpen" />

    <ExecutionDetail v-if="detail" />

    <HostsPage
      v-if="remoteRunTarget && isAdmin && !(view === 'management' && managementTab === 'hosts')"
      :key="remoteRunTarget"
      drawer-only
      :open-run-id="remoteRunTarget"
      @close="closeRemoteRunDrawer"
    />

    <StopExecutionDialog v-if="stoppingExecution && isAdmin" />

    <DeleteTaskDialog v-if="deletingTask && isAdmin" />

    <MemberEditor v-if="editingUser && isSuperAdmin" />

    <DeleteMemberDialog v-if="deletingUser && isSuperAdmin" />

    <PasswordDialog v-if="changePasswordOpen && canChangePassword" />
  </div>

  <ConnectionNotice />
  <ToastNotice v-if="toast.visible" />
</template>

<style>
#workspace-tools:empty {display:none}
#workspace-tools {display:flex;align-items:center;gap:10px}
#workspace-tools .center-actions,.auto-toolbar .center-actions {padding:0}
#workspace-tools .center-icon,#center-tools .center-icon,.auto-toolbar .center-icon,.filter-tools .center-icon {
  display:grid; place-items:center; width:36px; height:36px; border-radius:8px; padding:0; flex:none;
  border:1px solid var(--border);background:white;color:var(--muted);cursor:pointer
}
#workspace-tools .center-icon:hover,#center-tools .center-icon:hover,.auto-toolbar .center-icon:hover {background:#eaf0eb}
@media(max-width:620px){
  .workspace .workspace-header:has(#workspace-tools:not(:empty)){display:grid;grid-template-columns:1fr auto auto;row-gap:12px}
  .workspace-header:has(#workspace-tools:not(:empty)) .header-actions {display:contents}
  .workspace-header #workspace-tools:not(:empty){grid-area:2 / 1 / 3 / -1;justify-content:end}
  .workspace-header .live-state {grid-area:2 / 1 / 3 / 2}
}
</style>

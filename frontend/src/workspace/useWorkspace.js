import { monitorConnection } from '../lib/connection.js'
import { onBeforeUnmount, onMounted, provide, watch } from 'vue'
import { workspaceKey } from './context'
import * as format from '../lib/format'
import * as constants from '../lib/constants'
import { createAuthState, useAuth } from '../features/auth/useAuth'
import { createExecutionsState, useExecutions } from '../features/executions/useExecutions'
import { useRunFeedback } from '../features/executions/useRunFeedback'
import { createTasksState, useTasks } from '../features/tasks/useTasks'
import { createMembersState, useMembers } from '../features/members/useMembers'
import { createAppsState, useApps } from '../features/apps/useApps'
import { createEgoProfilesState, useEgoProfiles } from '../features/settings/useEgoProfiles'
import { createWorkspaceDataState, useWorkspaceData } from './useWorkspaceData'

export function useWorkspace() {
  const authState = createAuthState()
  const executionsState = createExecutionsState()
  const tasksState = createTasksState()
  const membersState = createMembersState()
  const appsState = createAppsState()
  const egoProfilesState = createEgoProfilesState()
  const workspaceState = createWorkspaceDataState()

  const auth = useAuth({
    authChecking: authState.authChecking,
    changePasswordOpen: authState.changePasswordOpen,
    clearSharedData: (...args) => workspace.clearSharedData(...args),
    handleSessionExpired: (...args) => workspace.handleSessionExpired(...args),
    loadAll: (...args) => workspace.loadAll(...args),
    loginBusy: authState.loginBusy,
    loginForm: authState.loginForm,
    me: authState.me,
    passwordForm: authState.passwordForm,
    saving: workspaceState.saving,
    showToast: (...args) => workspace.showToast(...args),
    stopPolling: () => workspace.stopPolling(),
    view: workspaceState.view,
  })

  const executions = useExecutions({
    EXECUTION_PAGE_SIZE: executionsState.EXECUTION_PAGE_SIZE,
    artifactDownload: executionsState.artifactDownload,
    detail: executionsState.detail,
    executionFilters: executionsState.executionFilters,
    executionHistory: executionsState.executionHistory,
    executionHistoryLoading: executionsState.executionHistoryLoading,
    executionHistoryError: executionsState.executionHistoryError,
    executionHistoryPage: executionsState.executionHistoryPage,
    executionHistoryTotal: executionsState.executionHistoryTotal,
    executions: executionsState.executions,
    handleSessionExpired: (...args) => workspace.handleSessionExpired(...args),
    isAdmin: auth.isAdmin,
    loadAll: (...args) => workspace.loadAll(...args),
    me: authState.me,
    navigateTo: (...args) => workspace.navigateTo(...args),
    showToast: (...args) => workspace.showToast(...args),
    stoppingBusy: executionsState.stoppingBusy,
    stoppingExecution: executionsState.stoppingExecution,
  })

  const tasks = useTasks({
    deletingTask: tasksState.deletingTask,
    detail: executionsState.detail,
    editingTask: tasksState.editingTask,
    executions: executionsState.executions,
    filters: tasksState.filters,
    isAdmin: auth.isAdmin,
    loadAll: (...args) => workspace.loadAll(...args),
    handleSessionExpired: (...args) => workspace.handleSessionExpired(...args),
    me: authState.me,
    navigateTo: (...args) => workspace.navigateTo(...args),
    remoteRunTarget: workspaceState.remoteRunTarget,
    openExecution: (...args) => executions.openExecution(...args),
    trackRun: (...args) => runFeedback.trackRun(...args),
    saving: workspaceState.saving,
    showToast: (...args) => workspace.showToast(...args),
    taskForm: tasksState.taskForm,
    taskIsActive: (...args) => executions.taskIsActive(...args),
    taskModalOpen: tasksState.taskModalOpen,
    tasks: tasksState.tasks,
    targetHosts: tasksState.targetHosts,
    targetHostsLoading: tasksState.targetHostsLoading,
  })

  const members = useMembers({
    creatingUser: membersState.creatingUser,
    deletingUser: membersState.deletingUser,
    deletingUserBusy: membersState.deletingUserBusy,
    editingUser: membersState.editingUser,
    isAdmin: auth.isAdmin,
    isSuperAdmin: auth.isSuperAdmin,
    logout: (...args) => auth.logout(...args),
    me: authState.me,
    savingUser: membersState.savingUser,
    showToast: (...args) => workspace.showToast(...args),
    userEditForm: membersState.userEditForm,
    userForm: membersState.userForm,
    users: membersState.users,
  })

  const apps = useApps({
    aiOpen: appsState.aiOpen,
    aiSourceThread: appsState.aiSourceThread,
    aiTaskId: appsState.aiTaskId,
    appForm: appsState.appForm,
    tasks: tasksState.tasks,
    tasksLoaded: workspaceState.tasksLoaded,
    isAdmin: auth.isAdmin,
    loadAll: (...args) => workspace.loadAll(...args),
    me: authState.me,
    navigateTo: (...args) => workspace.navigateTo(...args),
    openCreate: (...args) => workspace.openCreate(...args),
    showToast: (...args) => workspace.showToast(...args),
    uploadKey: appsState.uploadKey,
    uploading: appsState.uploading,
    uploadError: appsState.uploadError,
    uploadUncertain: appsState.uploadUncertain,
    requirementsReading: appsState.requirementsReading,
    handleSessionExpired: (...args) => workspace.handleSessionExpired(...args),
  })

  const egoProfiles = useEgoProfiles({
    egoProfiles: egoProfilesState.egoProfiles,
    egoProfilesLoaded: egoProfilesState.egoProfilesLoaded,
    egoProfilesLoading: egoProfilesState.egoProfilesLoading,
    handleSessionExpired: (...args) => workspace.handleSessionExpired(...args),
    me: authState.me,
    showToast: (...args) => workspace.showToast(...args),
  })

  const workspace = useWorkspaceData({
    activeExecutions: executions.activeExecutions,
    aiOpen: appsState.aiOpen,
    aiSourceThread: appsState.aiSourceThread,
    changePasswordOpen: authState.changePasswordOpen,
    deletingTask: tasksState.deletingTask,
    deletingUser: membersState.deletingUser,
    detail: executionsState.detail,
    editingUser: membersState.editingUser,
    executionFilters: executionsState.executionFilters,
    executionHistory: executionsState.executionHistory,
    executionHistoryError: executionsState.executionHistoryError,
    executionHistoryLoading: executionsState.executionHistoryLoading,
    executionHistoryPage: executionsState.executionHistoryPage,
    executionHistoryTotal: executionsState.executionHistoryTotal,
    executions: executionsState.executions,
    isAdmin: auth.isAdmin,
    loadExecutionHistory: (...args) => executions.loadExecutionHistory(...args),
    loading: workspaceState.loading,
    managementTab: workspaceState.managementTab,
    me: authState.me,
    remoteRunTarget: workspaceState.remoteRunTarget,
    saving: workspaceState.saving,
    settings: workspaceState.settings,
    stoppingExecution: executionsState.stoppingExecution,
    taskModalOpen: tasksState.taskModalOpen,
    tasks: tasksState.tasks,
    toast: workspaceState.toast,
    userEditForm: membersState.userEditForm,
    users: membersState.users,
    view: workspaceState.view,
    createObjectOpen: workspaceState.createObjectOpen,
    tasksLoaded: workspaceState.tasksLoaded,
    tasksLoadError: workspaceState.tasksLoadError,
    resetCreateSession: (...args) => apps.resetCreateSession(...args),
    resetExecutionSession: (...args) => executions.resetExecutionSession(...args),
    resetTaskSession: (...args) => tasks.resetTaskSession(...args),
    resetEgoProfiles: (...args) => egoProfiles.resetEgoProfiles(...args),
  })

  const runFeedback = useRunFeedback({
    me: authState.me,
    showToast: workspace.showToast,
    openExecution: (item) => {
      workspaceState.remoteRunTarget.value = null
      return executions.openExecution(item)
    },
    openRemoteRun: (id) => {
      executionsState.detail.value = null
      workspaceState.remoteRunTarget.value = id
    },
    navigateTo: workspace.navigateTo,
    handleSessionExpired: workspace.handleSessionExpired,
  })

  watch(() => executionsState.detail.value?.id, executions.resetArtifactDownload, { flush: 'sync' })
  const disconnect = monitorConnection(() => authState.me.value
    ? workspace.refreshAfterReconnect()
    : auth.checkAuth())
  onMounted(() => {
    document.addEventListener('keydown', workspace.handleKeydown)
    auth.checkAuth()
  })
  onBeforeUnmount(() => {
    document.removeEventListener('keydown', workspace.handleKeydown)
    disconnect()
    workspace.dispose()
    executions.resetArtifactDownload()
  })
  const context = {
    ...constants,
    ...format,
    ...authState,
    ...auth,
    ...executionsState,
    ...executions,
    ...tasksState,
    ...tasks,
    ...membersState,
    ...members,
    ...appsState,
    ...apps,
    ...egoProfilesState,
    ...egoProfiles,
    ...workspaceState,
    ...workspace,
  }
  provide(workspaceKey, context)
  return context
}

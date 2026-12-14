<script setup>
import { descriptionLength } from './taskDescription'
import { offline } from '../../lib/connection.js'
import { useVisibleInterval } from '../../lib/useVisibleTimer.js'
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { useWorkspaceContext } from '../../workspace/context'
import { hasTaskDraft } from '../apps/useApps'
import CreateTaskPage from '../apps/CreateTaskPage.vue'
import { triggerConfig, triggerDetail } from '../../lib/format'
import UiDialog from '../../components/UiDialog.vue'

const emit = defineEmits(['created', 'view-existing'])
const { me, isAdmin, tasks, targetHosts, loadTargetHosts, loadAll, appForm, createObjectOpen, uploadApp, uploading, uploadUncertain,
  requirementsReading, resetCreateSession, resolveUpload, taskNameConflict } = useWorkspaceContext()
const saveDisabled = computed(() => uploading.value || uploadUncertain.value || requirementsReading.value
  || descriptionLength(appForm.description, true) > 500 || appForm.project_loading || Boolean(appForm.dependency_status && !['ready', 'idle'].includes(appForm.dependency_status)))
const confirmDiscard = ref(false)
const cancelButton = ref(null)
let previousControl
const matches = ref([])
const saveButton = ref(null)
const viewError = ref('')
const computer = computed(() => appForm.target_host_id
  ? targetHosts.value.find(host => String(host.id) === String(appForm.target_host_id))?.name || '电脑 #' + appForm.target_host_id
  : '主控部署机')
const schedule = computed(() => triggerDetail({ trigger_type: appForm.trigger_type, trigger_config: triggerConfig(appForm) }))
let disposed = false

useVisibleInterval(() => {
  if (!matches.value.length && !confirmDiscard.value && !uploading.value && !uploadUncertain.value) {
    return loadTargetHosts({ quiet: true })
  }
}, 5000)

async function viewExisting(id) {
  const current = matches.value
  if (!tasks.value.some(task => task.id === id)) await loadAll({ quiet: true, includeAdmin: false })
  if (disposed || current !== matches.value) return
  if (tasks.value.some(task => task.id === id)) emit('view-existing', id)
  else viewError.value = '暂时无法打开此任务，请返回修改后重新核对。'
}

function returnToForm() {
  matches.value = []
  nextTick(() => saveButton.value?.focus({ preventScroll: true }))
}

function createAnyway() {
  if (!matches.value.length || uploading.value) return
  matches.value = []
  finish(uploadApp)
}

function close() {
  if (uploading.value) return
  if (!uploadUncertain.value && !hasTaskDraft(appForm)) {
    createObjectOpen.value = false
    return
  }
  previousControl = document.activeElement
  confirmDiscard.value = true
}

async function continueEditing() {
  confirmDiscard.value = false
  await nextTick()
  if (disposed) return
  const control = previousControl?.closest('.ui-dialog') && !previousControl.disabled ? previousControl : cancelButton.value
  control?.focus({ preventScroll: true })
}

async function finish(request) {
  if (confirmDiscard.value || !isAdmin.value || uploading.value || !me.value) return
  const owner = me.value
  const result = await request()
  if (!result || disposed || me.value !== owner) return
  if (result.kind === 'warning') {
    viewError.value = ''
    matches.value = result.matches
    return
  }
  emit('created', result)
  createObjectOpen.value = false
}

watch(me, () => { createObjectOpen.value = false }, { flush: 'sync' })
onBeforeUnmount(() => {
  disposed = true
  resetCreateSession()
})
</script>

<template>
  <UiDialog v-show="!matches.length && !confirmDiscard" title="新建任务" wide :close-disabled="uploading" @close="close">
    <CreateTaskPage embedded form-id="unified-create-task" :disabled="uploading" @submit="finish(() => uploadApp({ warnDuplicates: true }))" />
    <div v-if="uploadUncertain" class="creation-recovery">
      <button type="button" class="button secondary" :disabled="offline || uploading" @click="finish(resolveUpload)">核对创建结果</button>
      <button type="button" class="text-button" :disabled="offline || uploading" @click="finish(() => uploadApp({ retryUncertain: true }))">原请求重试</button>
    </div>
    <template #footer>
      <button ref="cancelButton" class="button secondary" type="button" :disabled="uploading" @click="close">取消</button>
      <button ref="saveButton" class="button primary" type="submit" form="unified-create-task" :disabled="offline || saveDisabled || Boolean(taskNameConflict)">{{ uploading ? '正在保存…' : '保存' }}</button>
    </template>
  </UiDialog>
  <UiDialog v-if="confirmDiscard" class="discard-warning" :title="uploadUncertain ? '保存结果尚未确认' : '任务尚未保存'" @close="continueEditing">
    <p v-if="uploadUncertain">任务可能已创建。退出会清空表单，建议先返回核对创建结果。</p>
    <p v-else>关闭后将丢失当前填写的任务配置，确定放弃吗？</p>
    <template #footer>
      <button type="button" class="button secondary" @click="createObjectOpen = false">放弃修改</button>
      <button type="button" class="button primary" @click="continueEditing">继续编辑</button>
    </template>
  </UiDialog>
  <UiDialog v-if="matches.length" class="duplicate-warning" title="发现可能重复的任务" @close="returnToForm">
    <p>以下任务的程序内容、执行电脑和触发方式与新任务相同。</p>
    <div class="duplicate-summary">
      <span>{{ computer }}</span><span>{{ schedule }}</span>
    </div>
    <ul class="duplicate-list">
      <li v-for="task in matches" :key="task.id">
        <div><strong>{{ task.name }}</strong><small :class="{ enabled: task.enabled }">{{ task.enabled ? '已启用' : '已停用' }}</small></div>
        <button type="button" class="text-button" @click="viewExisting(task.id)">查看已有任务</button>
      </li>
    </ul>
    <p v-if="viewError" class="danger-text" role="alert">{{ viewError }}</p>
    <template #footer>
      <button type="button" class="button secondary" @click="returnToForm">返回修改</button>
      <button type="button" class="button primary" :disabled="offline || saveDisabled" @click="createAnyway">仍然创建</button>
    </template>
  </UiDialog>
</template>

<style scoped>
.creation-recovery { display: flex; gap: 12px; flex-wrap: wrap; margin-top: 12px; }
.discard-warning :deep(.ui-dialog) { width: min(420px, 100%); }
.duplicate-warning :deep(.ui-dialog) { width: min(500px, 100%); }
.duplicate-warning :deep(.modal-body) { gap: 12px; }
.duplicate-summary { display: flex; gap: 6px 12px; flex-wrap: wrap; color: var(--muted); font-size: 13px; overflow-wrap: anywhere; }
.duplicate-list { margin: 0; padding: 0; list-style: none; border: 1px solid var(--border); border-radius: 8px; }
.duplicate-list li { display: flex; align-items: center; justify-content: space-between; flex-wrap: wrap; gap: 8px 16px; padding: 12px 14px; }
.duplicate-list li + li { border-top: 1px solid var(--border-soft); }
.duplicate-list li > div { display: grid; gap: 4px; min-width: 0; flex: 1 1 140px; overflow-wrap: anywhere; }
.duplicate-list strong { font-size: 14px; font-weight: 600; }
.duplicate-list small { font-size: 12px; color: var(--muted); }
.duplicate-list .enabled { color: var(--brand-strong); }
</style>

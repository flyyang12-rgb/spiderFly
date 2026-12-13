<script setup>
import { computed, ref } from 'vue'
import { request } from '../../lib/api'
import { offline } from '../../lib/connection.js'
import { useWorkspaceContext } from '../../workspace/context'
import TaskVersions from '../../TaskVersions.vue'
import ProgramPanel from './ProgramPanel.vue'
import TaskRunSettings from './TaskRunSettings.vue'
import ProjectVersions from './ProjectVersions.vue'
import UiDialog from '../../components/UiDialog.vue'

const {
  editingTask,
  tasks,
  isAdmin,
  isSuperAdmin,
  loadAll,
  saveTask,
  saving,
  taskForm,
  taskModalOpen,
  targetHosts,
  targetHostsLoading,
  handleSessionExpired,
} = useWorkspaceContext()

const publishing = ref(false)
const reviewing = ref(false)
const notice = ref(editingTask.value?.description_notice || '')
const helpPosition = ref(null)
const preview = ref(null)
const locked = computed(() => saving.value || publishing.value)

function showHelp(event) {
  const button = event.currentTarget
  if (event.type === 'focus' && !button.matches(':focus-visible')) return
  if (event.type === 'pointerenter' && event.pointerType !== 'mouse') return
  const top = button.closest('.modal-body').getBoundingClientRect().top
  helpPosition.value = button.getBoundingClientRect().top - top < 72 ? 'below' : 'above'
}

function dismissHelp(event) {
  if (!helpPosition.value) return
  event.stopPropagation()
  helpPosition.value = null
}

// 空表行是后端同步触发时间的标记，只在预览和比较时隐藏。
function previewText(text) {
  return (text || '').trim().replace(/\r?\n入库表$/, '')
}

function descriptionPreview({ description, notice = '' }) {
  const text = previewText(description)
  if (text && text === previewText(taskForm.description)) return { message: '说明无变化' }
  if (!text || text.endsWith('处理业务数据')) return { message: '未识别到任务用途' }
  return { description, notice, text }
}

async function recognize() {
  if (locked.value || reviewing.value || preview.value) return
  const current = editingTask.value
  helpPosition.value = null
  preview.value = { message: '正在识别…' }
  const pending = preview.value
  try {
    const result = await request('/tasks/' + current.id + '/description-preview?version=' + current.version, { method: 'POST' })
    if (pending !== preview.value) return
    preview.value = descriptionPreview(result)
  } catch (error) {
    if (error.status === 401) handleSessionExpired()
    else if (pending === preview.value) preview.value = { message: error.message || '识别暂不可用' }
  }
}

function applyDescription() {
  taskForm.description = preview.value.description
  notice.value = preview.value.notice || ''
  preview.value = null
}

function receiveVersion(next) {
  const previous = editingTask.value
  if (!previous || previous.id !== next.id) return
  preview.value = null
  notice.value = next.description_notice || ''
  if (taskForm.description === (previous.description || '')) taskForm.description = next.description || ''
  else if (taskForm.description !== next.description) notice.value = '保留了未保存的说明，请核对后再保存'
  editingTask.value = next
}

async function scriptUpdated() {
  const previous = editingTask.value
  await loadAll({ quiet: true })
  const latest = tasks.value.find(task => task.id === previous.id)
  if (previous === editingTask.value && latest?.version === previous.version + 1) receiveVersion(latest)
}

function projectUpdated(result) {
  if (editingTask.value?.id !== result.task) return
  receiveVersion({ ...editingTask.value, version: result.version, project_entry: result.entry,
    app_revision: result.revision, description: result.description, description_notice: result.description_notice })
  loadAll({ quiet: true })
}
</script>

<template>
  <UiDialog title="编辑任务" wide :inert="!!preview" :close-disabled="locked" @keydown.esc.capture="dismissHelp" @close="taskModalOpen = false">
    <fieldset class="task-edit-fields" :disabled="locked">
      <legend class="sr-only">任务设置</legend>
      <div class="editor-layout">
        <section class="editor-main" aria-label="任务内容">
          <div class="editor-section-heading"><h3>任务内容</h3></div>
          <label class="field"><span>任务名称</span><input v-model="taskForm.name" type="text" maxlength="100" placeholder="例如：订单同步" /></label>
          <div class="field">
            <div class="description-heading">
              <label for="editing-description">任务说明</label>
              <template v-if="isAdmin">
                <button class="recognize" type="button" :disabled="locked || reviewing || offline"
                  aria-describedby="recognize-help" aria-haspopup="dialog"
                  @pointerenter="showHelp" @pointerleave="helpPosition = null"
                  @focus="showHelp" @blur="helpPosition = null"
                  @click="recognize">重新识别</button>
                <span v-show="helpPosition && !preview" id="recognize-help" :class="helpPosition" role="tooltip">识别程序用途和入库表，<span>采用后替换原文。</span></span>
              </template>
            </div>
            <textarea id="editing-description" v-model="taskForm.description" rows="4" maxlength="500"
              placeholder="简述执行时间和用途"></textarea>
            <small v-if="notice">{{ notice }}</small>
          </div>
          <ProjectVersions v-if="editingTask?.project_entry && isSuperAdmin && !editingTask.target_host_id"
            :key="editingTask.id" :task="editingTask" @publishing="publishing = $event" @reviewing="reviewing = $event"
            @updated="projectUpdated" @unauthorized="handleSessionExpired" />
          <ProgramPanel v-else-if="editingTask?.project_entry" project :filename="editingTask.project_entry" />
          <TaskVersions v-else-if="editingTask" :key="editingTask.id" :task-id="editingTask.id" @activated="scriptUpdated"
            :filename="editingTask.script_filename" :app-id="editingTask.app_id" :remote="Boolean(editingTask.target_host_id)" />
        </section>
        <TaskRunSettings :form="taskForm" :hosts="targetHosts" :hosts-loading="targetHostsLoading" :show-target="isAdmin" :project="Boolean(editingTask?.project_entry)" :disabled="locked" :identity="editingTask?.id" @unauthorized="handleSessionExpired" />
      </div>
    </fieldset>
    <template #footer>
      <button class="button secondary" type="button" :disabled="locked" @click="taskModalOpen = false">取消</button>
      <button class="button primary" type="button" :disabled="offline || locked || reviewing" @click="saveTask">{{ saving ? '正在保存…' : '保存' }}</button>
    </template>
  </UiDialog>
  <UiDialog v-if="preview" class="recognition-dialog" title="识别结果" @close="preview = null">
    <div class="description-preview" aria-live="polite">
      <p v-if="preview.message">{{ preview.message }}</p>
      <p v-else class="suggestion">{{ preview.text }}</p>
      <small v-if="preview.notice?.includes('入库目标待核实')">入库表可能不全</small>
    </div>
    <template #footer>
      <button class="button secondary" type="button" @click="preview = null">{{ preview.description ? '保留原文' : '关闭' }}</button>
      <button v-if="preview.description" class="button primary" type="button" @click="applyDescription">采用说明</button>
    </template>
  </UiDialog>
</template>
<style scoped>
.description-heading { position: relative; display: flex; justify-content: space-between; align-items: center; }
#recognize-help {
  position: absolute; z-index: 2; right: 0; bottom: calc(100% + 7px); pointer-events: none;
  width: max-content; max-width: 100%; padding: 7px 11px; border-radius: 6px;
  background: #242d27; color: white; font-size: var(--workspace-caption); line-height: 1.6;
  box-shadow: 0 4px 14px #152c1b24;
}
#recognize-help span { display: inline-block; }
#recognize-help.below { bottom: auto; top: calc(100% + 7px); }
.recognize { border: 1px solid currentColor; border-radius: 6px; padding: 4px 10px; font-weight: 600; color: var(--brand-strong); background: transparent; cursor: pointer; font-size: var(--workspace-caption); }
.recognize:hover:enabled { background: var(--surface-subtle); }
.recognize:disabled { opacity: .55; cursor: default; }
.recognition-dialog :deep(.ui-dialog) { width: min(440px, 100%); }
.description-preview { display: grid; gap: 12px; overflow-wrap: anywhere; }
.description-preview p { margin: 0; white-space: pre-wrap; }
.description-preview small { color: var(--muted); }
.task-edit-fields { border: 0; padding: 0; margin: 0; min-width: 0; }
</style>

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
const recognizing = ref(false)
const notice = ref(editingTask.value?.description_notice || '')
const suggestion = ref(null)
const locked = computed(() => saving.value || publishing.value || recognizing.value)

async function recognize() {
  if (locked.value || reviewing.value) return
  const current = editingTask.value
  recognizing.value = true
  notice.value = ''
  suggestion.value = null
  try {
    const result = await request('/tasks/' + current.id + '/description-preview?version=' + current.version, { method: 'POST' })
    if (current !== editingTask.value) return
    notice.value = result.notice
    if (result.description === taskForm.description) {
      notice.value ||= '当前说明与识别结果一致'
    } else suggestion.value = result.description
  } catch (error) {
    if (error.status === 401) handleSessionExpired()
    else notice.value = error.message || '识别暂不可用'
  } finally {
    recognizing.value = false
  }
}

function receiveVersion(next) {
  const previous = editingTask.value
  if (!previous || previous.id !== next.id) return
  suggestion.value = null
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
  <UiDialog title="编辑任务" wide :close-disabled="locked" @close="taskModalOpen = false">
    <fieldset class="task-edit-fields" :disabled="locked">
      <legend class="sr-only">任务设置</legend>
      <div class="editor-layout">
        <section class="editor-main" aria-label="任务内容">
          <div class="editor-section-heading"><h3>任务内容</h3></div>
          <label class="field"><span>任务名称</span><input v-model="taskForm.name" type="text" maxlength="100" placeholder="例如：订单同步" /></label>
          <div class="field">
            <div class="description-heading">
              <label for="editing-description">任务说明</label>
              <button v-if="isAdmin" class="recognize" type="button" :disabled="locked || reviewing || offline"
                @click="recognize">{{ recognizing ? '正在识别…' : '重新识别' }}</button>
            </div>
            <textarea id="editing-description" v-model="taskForm.description" rows="4" maxlength="500"
              placeholder="简述执行时间和用途"></textarea>
            <small v-if="notice">{{ notice }}</small>
            <div v-if="suggestion" class="suggestion">
              <p>{{ suggestion }}</p>
              <button type="button" class="recognize" @click="taskForm.description = suggestion; suggestion = null">采用说明</button>
              <button type="button" class="recognize" @click="suggestion = null">保留原文</button>
            </div>
          </div>
          <ProjectVersions v-if="editingTask?.project_entry && isSuperAdmin && !editingTask.target_host_id"
            :key="editingTask.id" :task="editingTask" @publishing="publishing = $event" @reviewing="reviewing = $event"
            @updated="projectUpdated" @unauthorized="handleSessionExpired" />
          <ProgramPanel v-else-if="editingTask?.project_entry" project :filename="editingTask.project_entry" />
          <TaskVersions v-else-if="editingTask" :key="editingTask.id" :task-id="editingTask.id" @activated="scriptUpdated"
            :filename="editingTask.script_filename" :app-id="editingTask.app_id" :remote="Boolean(editingTask.target_host_id)" />
        </section>
        <TaskRunSettings :form="taskForm" :hosts="targetHosts" :hosts-loading="targetHostsLoading" :show-target="isAdmin" :project="Boolean(editingTask?.project_entry)" :show-notifications="!editingTask?.project_entry" :disabled="locked" :identity="editingTask?.id" @unauthorized="handleSessionExpired" />
      </div>
    </fieldset>
    <template #footer>
      <button class="button secondary" type="button" :disabled="locked" @click="taskModalOpen = false">取消</button>
      <button class="button primary" type="button" :disabled="offline || locked || reviewing" @click="saveTask">{{ saving ? '正在保存…' : '保存' }}</button>
    </template>
  </UiDialog>
</template>
<style scoped>
.description-heading { display: flex; justify-content: space-between; align-items: center; }
.recognize { border: 0; padding: 1px 0; color: var(--brand-strong); background: transparent; cursor: pointer; font-size: var(--workspace-caption); }
.recognize:disabled { opacity: .55; cursor: default; }
.suggestion { background: var(--surface-subtle); border: 1px solid var(--border); padding: 10px 12px; border-radius: 8px; }
.suggestion p { margin: 0 0 6px; white-space: pre-line; overflow-wrap: anywhere; }
.suggestion button + button { margin-left: 14px; color: var(--muted); }
.task-edit-fields { border: 0; padding: 0; margin: 0; min-width: 0; }
</style>

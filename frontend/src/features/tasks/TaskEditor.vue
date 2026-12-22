<script setup>
import { computed, ref } from 'vue'
import { offline } from '../../lib/connection.js'
import { useVisibleInterval } from '../../lib/useVisibleTimer.js'
import { useWorkspaceContext } from '../../workspace/context'
import TaskVersions from '../../TaskVersions.vue'
import ProgramPanel from './ProgramPanel.vue'
import TaskDescriptionFields from './TaskDescriptionFields.vue'
import TaskRunSettings from './TaskRunSettings.vue'
import ProjectVersions from './ProjectVersions.vue'
import UiDialog from '../../components/UiDialog.vue'

const {
  editingTask,
  deletingTask,
  tasks,
  isAdmin,
  isSuperAdmin,
  loadAll,
  loadTargetHosts,
  saveTask,
  saving,
  taskForm,
  taskModalOpen,
  targetHosts,
  targetHostsLoading,
  handleSessionExpired,
} = useWorkspaceContext()

const tooLong = computed(() => (taskForm.description || '').length > 500)
const publishing = ref(false)
const reviewing = ref(false)
const locked = computed(() => saving.value || publishing.value)

useVisibleInterval(() => {
  if (isAdmin.value && !offline.value && !locked.value && !reviewing.value) {
    return loadTargetHosts({ quiet: true })
  }
}, 5000)

function receiveVersion(next) {
  const previous = editingTask.value
  if (!previous || previous.id !== next.id) return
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
  receiveVersion({ ...editingTask.value, version: result.version, project_entry: result.entry, app_revision: result.revision })
  loadAll({ quiet: true })
}
</script>

<template>
  <UiDialog title="编辑任务" :inert="Boolean(deletingTask)" wide :close-disabled="locked" @close="taskModalOpen = false">
    <fieldset class="task-edit-fields" :disabled="locked">
      <legend class="sr-only">任务设置</legend>
      <div class="editor-layout">
        <section class="editor-main" aria-label="任务内容">
          <div class="editor-section-heading"><h3>任务内容</h3></div>
          <label class="field"><span>任务名称</span><input v-model="taskForm.name" type="text" maxlength="100" placeholder="例如：订单同步" /></label>
          <TaskDescriptionFields :form="taskForm" />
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
      <button v-if="isAdmin && editingTask" type="button" class="button ghost danger-text delete-task"
        :disabled="offline || locked || reviewing" @click="deletingTask = editingTask">删除任务</button>
      <button class="button secondary" type="button" :disabled="locked" @click="taskModalOpen = false">取消</button>
      <button class="button primary" type="button" :disabled="offline || locked || reviewing || tooLong" @click="saveTask">{{ saving ? '正在保存…' : '保存' }}</button>
    </template>
  </UiDialog>
</template>
<style scoped>
.delete-task { margin-right:auto }
.task-edit-fields { border: 0; padding: 0; margin: 0; min-width: 0; }
</style>

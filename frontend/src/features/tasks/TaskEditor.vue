<script setup>
import { tableLabel } from '../../lib/format'
import { descriptionFields, formatDescription } from '../taskCenter/taskDescription'
import { computed, ref } from 'vue'
import { request } from '../../lib/api'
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
function recognized(text) {
  const next = descriptionFields(text)
  const { project } = descriptionFields(taskForm.description)
  if (!project || next.project) return text
  return formatDescription({ ...next, project })
}

const publishing = ref(false)
const reviewing = ref(false)
const notice = ref(editingTask.value?.description_notice || '')
const helpPosition = ref(null)
const preview = ref(null)
const locked = computed(() => saving.value || publishing.value)

useVisibleInterval(() => {
  if (isAdmin.value && !offline.value && !locked.value && !preview.value && !reviewing.value) {
    return loadTargetHosts({ quiet: true })
  }
}, 5000)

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

function descriptionPreview({ description, notice = '', candidates = [] }) {
  const current = descriptionFields(taskForm.description)
  const next = descriptionFields(description)
  const replace = Boolean(current.tables && next.tables && current.tables !== next.tables)
  const uncertain = notice.includes('入库目标待核实')
  const unknown = !next.purpose || next.purpose.endsWith('处理业务数据')
  if (!uncertain && !candidates.length && !next.tables && !current.tables && current.purpose.trim() === next.purpose.trim()) {
    return { message: '说明无变化' }
  }
  if (unknown && !next.tables && !uncertain && !candidates.length) return { message: '未识别到任务用途' }
  return { next, current, notice, uncertain, candidates, replace, useTables: !replace, unknown }
}

async function recognize() {
  if (locked.value || reviewing.value || preview.value) return
  const current = editingTask.value
  helpPosition.value = null
  preview.value = { message: '正在识别…' }
  const pending = preview.value
  try {
    const { project } = descriptionFields(taskForm.description)
    const result = await request('/tasks/' + current.id + '/description-preview?version=' + current.version, {
      method: 'POST', body: JSON.stringify({ project_hint: project }),
    })
    if (pending !== preview.value) return
    preview.value = descriptionPreview(result)
  } catch (error) {
    if (error.status === 401) handleSessionExpired()
    else if (pending === preview.value) preview.value = { message: error.message || '识别暂不可用' }
  }
}

function applyDescription(tablesOnly = false) {
  const { next, current, useTables, unknown } = preview.value
  taskForm.description = formatDescription({
    ...next, project: current.project, purpose: unknown || tablesOnly ? current.purpose : next.purpose,
    tables: (tablesOnly || useTables) && next.tables ? next.tables : current.tables,
  })
  notice.value = preview.value.notice || ''
  preview.value = null
}

function receiveVersion(next) {
  const previous = editingTask.value
  if (!previous || previous.id !== next.id) return
  preview.value = null
  notice.value = next.description_notice || ''
  if (taskForm.description === (previous.description || '')) taskForm.description = recognized(next.description || '')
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
          <TaskDescriptionFields :form="taskForm" :notice="notice">
            <template v-if="isAdmin">
              <button class="recognize" type="button" :disabled="locked || reviewing || offline"
                aria-describedby="recognize-help" aria-haspopup="dialog"
                @pointerenter="showHelp" @pointerleave="helpPosition = null"
                @focus="showHelp" @blur="helpPosition = null"
                @click="recognize">重新识别</button>
              <span v-show="helpPosition && !preview" id="recognize-help" :class="helpPosition" role="tooltip">识别程序用途和关联数据表，<span>采用后更新任务说明和表名。</span></span>
            </template>
          </TaskDescriptionFields>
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
      <button class="button primary" type="button" :disabled="offline || locked || reviewing || tooLong" @click="saveTask">{{ saving ? '正在保存…' : '保存' }}</button>
    </template>
  </UiDialog>
  <UiDialog v-if="preview" class="recognition-dialog" title="识别结果" @close="preview = null">
    <div class="description-preview" aria-live="polite">
      <p v-if="preview.message">{{ preview.message }}</p>
      <template v-else>
        <p v-if="!preview.unknown" class="suggestion">{{ preview.next.purpose }}</p>
        <div v-if="preview.next.tables" class="found-tables">
          <small>识别到的写入表</small>
          <strong :title="preview.next.tables">{{ tableLabel(preview.next.tables) }}</strong>
          <small v-if="preview.notice.includes('AGENTS.md')">已根据项目 AGENTS.md 补全库名</small>
        </div>
        <p v-if="preview.candidates.length" :title="preview.candidates.join('、')" class="unconfirmed">检测到写入 {{ tableLabel(preview.candidates) }}，请核对库名和模式名。</p>
        <p v-else-if="preview.uncertain" class="unconfirmed">{{ preview.next.tables ? '可能还有其他写入表，请核对。' : '未能确认完整表名。' }}</p>
        <label v-if="preview.replace && !preview.unknown" class="replace-table"><input type="checkbox" v-model="preview.useTables">{{ tableLabel(preview.current.tables) === tableLabel(preview.next.tables) ? '采用说明时同时更新库名和模式名' : '采用说明时同时替换表名' }}</label>
        <small v-if="preview.current.tables && (!preview.next.tables || tableLabel(preview.current.tables) !== tableLabel(preview.next.tables))"
          :title="preview.current.tables">{{ preview.next.tables ? '现有表名' : '保留现有表名' }}　{{ tableLabel(preview.current.tables) }}</small>
      </template>
    </div>
    <template #footer>
      <button class="button secondary" type="button" @click="preview = null">{{ preview.next ? '保留原文' : '关闭' }}</button>
      <button v-if="preview.next?.tables && preview.next.tables !== preview.current.tables" type="button"
        class="button" :class="preview.unknown ? 'primary' : 'secondary'" @click="applyDescription(true)">仅采用表名</button>
      <button v-if="preview.next && !preview.unknown" class="button primary" type="button" @click="applyDescription()">{{ preview.replace && preview.useTables ? '全部采用' : '采用说明' }}</button>
    </template>
  </UiDialog>
</template>
<style scoped>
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
.recognition-dialog :deep(.ui-dialog) { width: min(460px, 100%); }
.recognition-dialog :deep(footer) { flex-wrap: wrap; }
.description-preview { display: grid; gap: 12px; overflow-wrap: anywhere; }
.description-preview p { margin: 0; white-space: pre-wrap; }
.description-preview small { color: var(--muted); }
.found-tables { display: grid; gap: 6px; background: var(--surface-subtle); padding: 12px; border-radius: 8px; }
.found-tables strong { color: var(--brand-strong); font-weight: 550; }
.replace-table { display: flex; align-items: center; gap: 8px; cursor: pointer; }
.replace-table input { accent-color: var(--brand); width: 16px; height: 16px; margin: 0; }
.unconfirmed { color: #885611; font-size: var(--workspace-body); }
.task-edit-fields { border: 0; padding: 0; margin: 0; min-width: 0; }
</style>

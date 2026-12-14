<script setup>
import { descriptionLength } from '../taskCenter/taskDescription'
import { offline } from '../../lib/connection.js'
import UiSelect from '../../components/UiSelect.vue'
import { computed, onMounted } from 'vue'
import { useWorkspaceContext } from '../../workspace/context'
import TaskDescriptionFields from '../tasks/TaskDescriptionFields.vue'
import TaskRunSettings from '../tasks/TaskRunSettings.vue'
import DependencyFields from './DependencyFields.vue'

const props = defineProps({ embedded: Boolean, disabled: Boolean, formId: { type: String, default: 'create-task-form' } })
const emit = defineEmits(['submit'])
const { appForm, isAdmin, openAi, selectScript, loadTargetHosts, targetHosts, targetHostsLoading,
  taskNameConflict, uploadApp, uploadKey, uploading, uploadError, uploadUncertain, requirementsReading, handleSessionExpired } = useWorkspaceContext()
const project = computed(() => /\.zip$/i.test(appForm.script?.name || ''))
onMounted(loadTargetHosts)
function dependencies({ status, result }) {
  appForm.dependency_status = status
  // Older controllers understand a single note and only analyze completely blank ones.
  appForm.table_scan = result ? result.table_scan ?? null : undefined
}
function submit() {
  if (taskNameConflict.value || descriptionLength(appForm.description, true) > 500) return
  if (props.embedded) emit('submit')
  else uploadApp()
}
</script>

<template>
  <section :class="embedded ? 'create-task-embedded' : 'view-stack'">
    <section v-if="!embedded" class="panel create-ai-entry"><div><strong>用 AI 创建任务</strong></div><button class="button secondary" type="button" @click="openAi()" :disabled="offline">AI 创建</button></section>
    <section v-if="isAdmin" :class="{ panel: !embedded }">
      <form :id="formId" class="app-upload-form" @submit.prevent="!offline && submit()">
        <fieldset class="create-task-fields" :disabled="disabled || uploading || uploadUncertain">
          <legend class="sr-only">单任务设置</legend>
          <div v-if="uploadError" class="creation-feedback error" role="alert">{{ uploadError }}</div>
          <div class="editor-layout">
            <section class="editor-main" aria-label="任务内容">
              <div class="editor-section-heading"><h3>任务内容</h3></div>
              <label class="upload-file-card required-file script-upload" :class="{ selected: appForm.script }">
                <input :key="uploadKey" type="file" accept=".py,.zip,text/x-python,application/zip" @change="selectScript" />
                <span class="upload-file-mark">{{ project ? "ZIP" : "PY" }}</span>
                <span class="upload-file-copy"><strong>{{ appForm.script?.name || '上传脚本或项目' }}</strong><small>{{ appForm.script ? (project ? 'ZIP 项目包' : 'Python 脚本') : '选择 .py 或 .zip 文件，自动填写任务名称' }}</small></span>
                <span class="upload-file-action">{{ appForm.script ? '更换文件' : '选择文件' }}</span>
              </label>
              <label v-if="project" class="field">
                <span>项目入口</span>
                <UiSelect v-model="appForm.project_entry" label="项目入口" :options="appForm.project_entries.map(entry => ({ value: entry, label: entry }))" :disabled="appForm.project_loading" :placeholder="appForm.project_loading ? '正在读取项目文件…' : '选择要启动的 Python 文件'" required />
              </label>
              <DependencyFields v-if="appForm.script && (!project || appForm.project_entry)" :project-entry="appForm.project_entry" :manual-input="false" :key="uploadKey" :script="appForm.script" v-model:requirements="appForm.requirements_text" v-model="appForm.dependency_decisions" :target="appForm.target_host_id" :disabled="disabled || uploading || uploadUncertain" preview-tables @state="dependencies" @unauthorized="handleSessionExpired" />
              <label class="field task-name-field">
                <span>任务名称<small :id="formId + '-name-hint'" role="status">{{ taskNameConflict }}</small></span>
                <input v-model="appForm.name" type="text" aria-label="任务名称" :aria-invalid="Boolean(taskNameConflict)"
                  :aria-describedby="taskNameConflict ? formId + '-name-hint' : undefined"
                  @input="appForm.name_from_file = false" maxlength="100" required placeholder="例如：财务日报" />
              </label>
              <TaskDescriptionFields :form="appForm" creating />
            </section>
            <TaskRunSettings :form="appForm" :hosts="targetHosts" :hosts-loading="targetHostsLoading" :project="project" :disabled="disabled || uploading || uploadUncertain" :identity="uploadKey" creating @unauthorized="handleSessionExpired" />
          </div>
        </fieldset>
        <div v-if="!embedded" class="upload-actions"><button class="button primary" type="submit" :disabled="offline || descriptionLength(appForm.description, true) > 500 || Boolean(taskNameConflict) || (uploading || uploadUncertain || requirementsReading || Boolean(appForm.dependency_status && !['ready','idle'].includes(appForm.dependency_status)))">{{ uploading ? '正在创建…' : '创建任务' }}</button></div>
      </form>
    </section>
  </section>
</template>

<style scoped>
.create-task-embedded, .create-task-fields { display: grid; min-width: 0; }
.create-task-fields { border: 0; padding: 0; margin: 0; width: 100%; gap: 16px; }
.editor-main { gap: 14px; }
.editor-main > :deep(.dependency-fields) { margin-top: -6px; }
.task-name-field > span { display: flex; align-items: baseline; justify-content: space-between; gap: 6px; }
.task-name-field small { color: #b73d2a; font-size: 12px; font-weight: 400; }
.field.task-name-field input[type="text"][aria-invalid="true"] { border-color: var(--coral); }
.task-name-field input[aria-invalid="true"]:focus { box-shadow: 0 0 0 3px var(--coral-soft); }
.create-task-embedded .app-upload-form { padding: 0; min-width: 0; }
.script-upload { min-height: 72px; padding: 14px 16px; gap: 14px; border-color: #bdd9c6; border-radius: 12px; background: #fbfdfb; }
.script-upload:hover { background: var(--brand-soft); border-color: var(--brand); }
.script-upload:focus-within { outline: 2px solid var(--brand); outline-offset: 3px; }
.script-upload .upload-file-mark { width: 42px; height: 46px; border-radius: 10px; font-size: 12px; }
.script-upload .upload-file-copy { gap: 6px; }
.script-upload .upload-file-copy strong { white-space: normal; overflow-wrap: anywhere; font-size: var(--ui-heading); font-weight: 600; }
.script-upload .upload-file-copy small { white-space: normal; overflow-wrap: anywhere; color: var(--muted); font-size: var(--workspace-caption); }
.script-upload .upload-file-action { font-size: var(--workspace-body); }
.creation-feedback.error { padding: 12px; border: 1px solid #f0c2b7; border-radius: 8px; background: var(--coral-soft); color: #ad4935; font-size: var(--workspace-body); overflow-wrap: anywhere; }
@media (max-width: 420px) { .script-upload { padding: 16px; grid-template-columns: 38px minmax(0, 1fr); } .script-upload .upload-file-action { grid-column: 2; } .script-upload .upload-file-mark { width: 36px; height: 40px; } }
</style>

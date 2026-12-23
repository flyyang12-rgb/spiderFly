<script setup>
import { offline, lastUpdate } from '../../lib/connection'
import { useWorkspaceContext } from '../../workspace/context'
import { hostStateLabels } from '../hosts/useHosts'
import FieldHelp from '../../components/FieldHelp.vue'
import UiSelect from '../../components/UiSelect.vue'
import { computed } from 'vue'
import TaskOwnerSelect from './TaskOwnerSelect.vue'
import TaskEgoPicker from './TaskEgoPicker.vue'
import PlanFields from '../schedule/PlanFields.vue'

const props = defineProps({
  form: { type: Object, required: true }, hosts: { type: Array, default: () => [] },
  hostsLoading: Boolean, disabled: Boolean, showTarget: { type: Boolean, default: true },
  project: Boolean, creating: Boolean, identity: { type: [String, Number], default: '' },
})
const emit = defineEmits(['unauthorized'])

const { isAdmin, runningExecution, settings, tasksLoaded } = useWorkspaceContext()
const stateLabels = { ...hostStateLabels, idle: '空闲', non_dispatch: '暂不可调度', uncertain: '待确认', unknown: '状态未知' }
const controllerState = computed(() => {
  if (offline.value || !tasksLoaded.value || !lastUpdate.value || settings.value.queue_worker !== 'running') return 'unknown'
  return runningExecution.value ? 'running' : 'idle'
})
const computers = computed(() => {
  const options = [{ value: '', label: '主控部署机', state: controllerState.value }]
  for (const host of props.hosts) {
    const approved = host.approval_status === 'approved'
    const state = approved ? (offline.value ? 'unknown' : host.state) : host.approval_status
    options.push({
      value: String(host.id),
      label: host.name,
      state: stateLabels[state] ? state : 'unknown',
      disabled: !approved,
    })
  }
  if (!props.hostsLoading && props.form.target_host_id && !options.some(item => item.value === props.form.target_host_id)) {
    options.push({ value: props.form.target_host_id, label: '电脑 #' + props.form.target_host_id, state: 'missing', disabled: true })
  }
  return options
})
const computerHint = computed(() => {
  const target = props.form.target_host_id
  const item = computers.value.find(option => option.value === target)
  const host = props.hosts.find(row => String(row.id) === target)
  const zip = props.project && host && !host.supports_project_zip
  if (props.hostsLoading) return ''
  if (item?.disabled) return '此电脑不可用，请重新选择'
  const hint = {
    running: '电脑忙时，任务会排队',
    stopping: '当前任务停止后可运行',
    offline: '可保存，电脑恢复上线后才能执行',
    non_dispatch: '恢复调度后可运行',
    upgrading: '升级完成后可运行',
    uncertain: '请先确认上次运行状态',
  }[item?.state]
  return [hint, zip && 'ZIP 任务需 Agent 0.5.3 或以上，当前可保存计划'].filter(Boolean).join('。')
})
</script>

<template>
  <section class="editor-aside task-run-settings" aria-label="运行设置">
    <FieldHelp class="editor-section-heading" label="运行时限" below>
      <h3>运行设置</h3>
      <template #hint>单次运行最长 10 分钟，排队不计时。</template>
    </FieldHelp>
    <div v-if="creating && isAdmin" class="field"><span>负责人</span>
      <TaskOwnerSelect v-model="form.owner_id" :disabled="disabled" />
    </div>
    <label v-if="showTarget" class="field schedule-target-field computer-picker"><span>运行电脑</span>
      <UiSelect v-model="form.target_host_id" label="运行电脑" :disabled="disabled || hostsLoading" :options="computers">
        <template #option="{ option }">
          <span class="computer-option">
            <span class="computer-name" :title="option.label">{{ option.label }}</span>
            <span class="computer-state" :data-state="option.state">{{ stateLabels[option.state] || '已移除' }}</span>
          </span>
        </template>
      </UiSelect>
      <small v-if="computerHint">{{ computerHint }}</small>
    </label>
    <TaskEgoPicker v-model="form.ego_profiles" :disabled="disabled" />
    <PlanFields :form="form" :creating="creating" :enabled="form.enabled" :remote="Boolean(form.target_host_id)" :disabled="disabled" :identity="identity" @unauthorized="emit('unauthorized')" />
    <div class="editor-enable-row">
      <span>启用任务</span>
      <button class="switch-row" type="button" role="switch" aria-label="启用任务" :aria-checked="form.enabled" :disabled="disabled" @click="form.enabled = !form.enabled"><i :class="{ active: form.enabled }"><b></b></i></button>
    </div>
  </section>
</template>

<style scoped>
.task-run-settings { gap: 10px; padding: 16px 18px; }
.task-run-settings .editor-section-heading { justify-content: flex-start; }
.editor-enable-row { display: flex; align-items: center; justify-content: space-between; gap: 12px; border-top: 1px solid var(--border); padding-top: 10px; font-size: var(--workspace-body); }
.editor-enable-row .switch-row { height: 28px; font-size: var(--workspace-body); }
.computer-picker :deep(.ui-select-option) { position: relative; padding-right: 34px; }
.computer-picker :deep(.ui-select-option > b) { position: absolute; right: 10px; }
.computer-option { display: flex; flex: 1; align-items: center; justify-content: space-between; gap: 10px; min-width: 0; }
.computer-name { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.computer-state { display: inline-flex; align-items: center; flex: none; gap: 6px; color: var(--muted); font-size: 13px; white-space: nowrap; }
.computer-state::before { content: ''; width: 7px; height: 7px; border-radius: 50%; background: #89948c; }
.computer-state[data-state="idle"] { color: var(--brand-strong); }
.computer-state[data-state="idle"]::before { background: var(--brand); }
.computer-state:is([data-state="running"], [data-state="stopping"], [data-state="upgrading"], [data-state="uncertain"]) { color: #945800; }
.computer-state:is([data-state="running"], [data-state="stopping"], [data-state="upgrading"], [data-state="uncertain"])::before { background: #dc8a19; }
@media (max-width: 420px) {
  .task-run-settings { padding: 14px 10px; }
}
</style>

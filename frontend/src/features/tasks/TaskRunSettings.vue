<script setup>
import { offline, lastUpdate } from '../../lib/connection'
import { useWorkspaceContext } from '../../workspace/context'
import { hostStateLabels } from '../hosts/useHosts'
import UiSelect from '../../components/UiSelect.vue'
import { computed } from 'vue'
import PlanFields from '../schedule/PlanFields.vue'

const props = defineProps({
  form: { type: Object, required: true }, hosts: { type: Array, default: () => [] },
  hostsLoading: Boolean, disabled: Boolean, showTarget: { type: Boolean, default: true },
  showNotifications: { type: Boolean, default: true },
  project: Boolean, creating: Boolean, identity: { type: [String, Number], default: '' },
})
const emit = defineEmits(['unauthorized'])
const notificationSummary = computed(() => [props.form.notify_on_success && '成功', props.form.notify_on_failure && '失败'].filter(Boolean).join('、') || '未开启')

const { runningExecution, settings, tasksLoaded } = useWorkspaceContext()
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
      label: host.name + (approved || props.creating ? '' : '（不可用）'),
      state: stateLabels[state] ? state : 'unknown',
      disabled: !approved,
    })
  }
  if (props.creating && props.form.target_host_id && !options.some(item => item.value === props.form.target_host_id)) {
    options.push({ value: props.form.target_host_id, label: '电脑 #' + props.form.target_host_id, state: 'missing', disabled: true })
  }
  return options
})
const computerHint = computed(() => {
  const target = props.form.target_host_id
  const item = computers.value.find(option => option.value === target)
  const host = props.hosts.find(row => String(row.id) === target)
  const zip = props.project && host && !host.supports_project_zip
  const fallback = target ? '离线或忙碌时排队。' : '部署 SpiderFly 的电脑。'
  const zipHint = 'ZIP 任务需 Agent 0.5.3 或以上，当前可保存计划。'
  if (!props.creating) return zip ? zipHint : fallback
  if (item?.disabled) return '此电脑当前不可用，请重新选择。'
  const hint = {
    idle: target ? '电脑在线，可以接收任务。' : fallback,
    running: '执行时若电脑仍忙，任务会排队。',
    stopping: '正在停止当前任务，空闲后可执行。',
    offline: '可以保存，电脑恢复上线后才能执行。',
    non_dispatch: '调度暂不可用，恢复后才能执行。',
    upgrading: '电脑正在升级，升级完成后可执行。',
    uncertain: '当前任务状态待确认，确认后再调度。',
    unknown: '暂时无法获取电脑状态。',
  }[item?.state]
  if (zip) return hint && item.state !== 'idle' ? hint + ' ' + zipHint : zipHint
  return hint || fallback
})
</script>

<template>
  <section :class="creating ? 'create-settings' : 'editor-aside task-run-settings'" aria-label="运行设置">
    <div v-if="!creating" class="editor-section-heading"><h3>运行设置</h3></div>
    <div :class="{ 'program-target': creating }">
      <h3 v-if="creating">执行程序与电脑</h3>
      <slot name="program" />
      <label v-if="showTarget" class="field schedule-target-field" :class="{ 'computer-picker': creating }"><span>运行电脑</span>
        <UiSelect v-model="form.target_host_id" label="运行电脑" :disabled="disabled || hostsLoading" :options="computers">
          <template v-if="creating" #option="{ option }">
            <span class="computer-option">
              <span class="computer-name" :title="option.label">{{ option.label }}</span>
              <span class="computer-state" :data-state="option.state">{{ stateLabels[option.state] || '已移除' }}</span>
            </span>
          </template>
        </UiSelect>
        <small>{{ computerHint }}</small>
      </label>
    </div>
    <PlanFields :form="form" :creating="creating" :enabled="form.enabled" :remote="Boolean(form.target_host_id)" :disabled="disabled" :identity="identity" @unauthorized="emit('unauthorized')" />
    <component :is="creating ? 'details' : 'div'" class="run-options">
      <summary v-if="creating">高级设置</summary>
      <slot name="advanced" />
      <div class="editor-enable-row">
        <span>{{ creating ? '创建后启用' : '启用任务' }}</span>
        <button class="switch-row" type="button" role="switch" :aria-label="creating ? '创建后启用' : '启用任务'" :aria-checked="form.enabled" :disabled="disabled" @click="form.enabled = !form.enabled"><i :class="{ active: form.enabled }"><b></b></i><span>{{ form.enabled ? '已启用' : '已停用' }}</span></button>
      </div>
      <details v-if="showNotifications" class="editor-disclosure notification-disclosure">
        <summary><span>飞书通知</span><small>{{ notificationSummary }}</small></summary>
        <div class="notification-options">
          <label><input v-model="form.notify_on_success" type="checkbox" :disabled="disabled" />成功时通知</label>
          <label><input v-model="form.notify_on_failure" type="checkbox" :disabled="disabled" />失败时通知</label>
          <label :class="{ disabled: !form.notify_on_failure }"><input v-model="form.failure_screenshot" type="checkbox" :disabled="disabled || !form.notify_on_failure" />失败附带截图</label>
        </div>
      </details>
    </component>
    <p v-if="!creating" class="editor-footnote">最长运行 10 分钟，排队不计时。</p>
  </section>
</template>

<style scoped>
.task-run-settings { gap: 10px; padding: 16px 18px; }
.editor-enable-row { display: flex; align-items: center; justify-content: space-between; gap: 12px; border-top: 1px solid var(--border); padding-top: 10px; font-size: var(--workspace-body); }
.editor-enable-row .switch-row { height: 28px; font-size: var(--workspace-body); }
.notification-disclosure { border-top: 1px solid var(--border); padding-top: 10px; }
.notification-options { display: flex; flex-wrap: wrap; gap: 12px 16px; border: 0; background: transparent; padding: 12px 0 0; }
.notification-options label { font-size: var(--workspace-body); white-space: normal; }
.notification-options input { width: 15px; height: 15px; margin: 0; }
.create-settings, .program-target, .run-options { display: grid; gap: 12px; min-width: 0; }
.create-settings { gap: 20px; }
.program-target { padding: 14px 16px; border: 1px solid var(--border); border-radius: 10px; }
.program-target h3 { margin: 0; font-size: var(--ui-heading); }
details.run-options { display: block; border-top: 1px solid var(--border-soft); padding-top: 12px; }
details.run-options > summary { cursor: pointer; font-size: var(--workspace-body); font-weight: 600; }
details.run-options[open] > :not(summary) { margin-top: 12px; }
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
</style>

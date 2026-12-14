<script setup>
import { offline } from '../../lib/connection.js'
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { request } from '../../lib/api'
import { emptyPlan, readPlan, planBody, validatePlan } from '../../lib/plans'
import { useWorkspaceContext } from '../../workspace/context'
import UiDialog from '../../components/UiDialog.vue'
import PlanFields from './PlanFields.vue'

const props = defineProps({ taskId: { type: Number, required: true } })
const emit = defineEmits(['close', 'saved'])
const { me, isAdmin, handleSessionExpired, showToast } = useWorkspaceContext()
const selectedId = computed(() => String(props.taskId))
const tasks = ref([])
const optionsReady = ref(false)
const loading = ref(true)
const busy = ref(false)
const error = ref('')
const form = reactive(emptyPlan())
let editVersion = null
const selected = computed(() => tasks.value.find(item => String(item.id) === selectedId.value))
const controllers = new Set()
let disposed = false
let loadSequence = 0

async function api(path, options = {}) {
  const controller = new AbortController()
  controllers.add(controller)
  try { return await request(path, { ...options, signal: controller.signal }) }
  finally { controllers.delete(controller) }
}
function fail(failure, target = error) {
  if (disposed || failure?.name === 'AbortError') return
  target.value = failure?.message || '连接失败，请重试'
  if (failure?.status === 401) handleSessionExpired()
}
async function loadOptions() {
  const sequence = ++loadSequence
  const owner = me.value
  loading.value = true
  error.value = ''
  optionsReady.value = false
  try {
    const result = await api('/tasks')
    if (disposed || sequence !== loadSequence || me.value !== owner) return
    if (!Array.isArray(result)) throw new Error('任务列表返回格式不完整，请重试')
    tasks.value = result
    optionsReady.value = true
    if (!selected.value) error.value = '记录尚未加载，请刷新核对，避免重复创建。'
  } catch (failure) { if (sequence === loadSequence) fail(failure) }
  finally { if (!disposed && sequence === loadSequence && me.value === owner) loading.value = false }
}
async function refreshOptions() {
  const identity = selectedId.value
  const draft = { ...form, weekly_days: [...form.weekly_days] }
  const version = editVersion
  await loadOptions()
  await nextTick()
  if (!disposed && identity === selectedId.value) { Object.assign(form, draft); editVersion = version }
}
watch(selected, item => {
  error.value = ''
  Object.assign(form, readPlan(item))
  editVersion = item?.version
})
async function save() {
  if (!isAdmin.value || busy.value || loading.value || !selected.value || !optionsReady.value) return
  const planError = validatePlan(form, Boolean(selected.value.target_host_id))
  if (planError) { error.value = planError; return }
  const item = selected.value
  const owner = me.value
  busy.value = true
  error.value = ''
  try {
    const body = { version: editVersion, ...planBody(form) }
    await api(`/tasks/${item.id}`, { method: 'PATCH', body: JSON.stringify(body) })
    if (disposed || me.value !== owner) return
    showToast('success', `任务定时已${form.trigger_type !== 'manual' ? '保存' : '关闭'}`)
    emit('saved')
    emit('close')
  } catch (failure) { fail(failure) }
  finally { if (!disposed) busy.value = false }
}
onMounted(loadOptions)
watch(me, (owner, previous) => { if (owner !== previous) { disposed = true; for (const controller of controllers) controller.abort(); emit('close') } }, { flush: 'sync' })
onBeforeUnmount(() => { disposed = true; loadSequence++; for (const controller of controllers) controller.abort() })
</script>

<template>
  <UiDialog title="设置定时" :close-disabled="busy" @close="emit('close')">
    <form id="unified-plan-form" class="plan-form" @submit.prevent="!offline && save()">
      <p v-if="loading" role="status">正在读取任务…</p>
      <p v-else-if="selected" class="plan-hint">{{ selected.name }}</p>
      <PlanFields :key="selectedId" :form="form" :enabled="selected?.enabled" :remote="Boolean(selected?.target_host_id)" :disabled="busy || loading || !selected" :identity="selectedId" @unauthorized="handleSessionExpired" />
      <div v-if="error" class="plan-error" role="alert">{{ error }}<button v-if="!busy" class="text-button" type="button" @click="refreshOptions" :disabled="offline">刷新选项</button></div>
    </form>
    <template #footer><button class="button secondary" type="button" :disabled="busy" @click="emit('close')">取消</button><button class="button primary" type="submit" form="unified-plan-form" :disabled="offline || (busy || loading || !selected || !optionsReady)">{{ busy ? '正在保存…' : '保存定时' }}</button></template>
  </UiDialog>
</template>

<style scoped>
.plan-form { display: grid; min-width: 0; grid-template-columns: minmax(0, 1fr); gap: 16px; }
.plan-form .field { display: grid; align-items: normal; gap: 6px; }
.plan-form select, .plan-form input[type=time] { min-width: 0; max-width: 100%; }
.plan-hint { margin: 0; color: var(--muted); font-size: 12px; overflow-wrap: anywhere; }
.plan-error { padding: 12px; border: 1px solid #f0c2b7; border-radius: 8px; color: #ad4935; background: var(--coral-soft); font-size: 12px; overflow-wrap: anywhere; }
</style>

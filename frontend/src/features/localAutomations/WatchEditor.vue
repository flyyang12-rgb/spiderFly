<script setup>
import { useWorkspaceContext } from '../../workspace/context'
import { useLocalT3 } from '../../lib/localT3'
import { useTableInput } from '../../lib/useTableInput'
import { computed, ref, watch } from 'vue'
import UiDialog from '../../components/UiDialog.vue'
import UiSelect from '../../components/UiSelect.vue'
import WorkspaceIcon from '../../components/WorkspaceIcon.vue'
import HarnessIcon from './HarnessIcon.vue'
import { request } from '../../lib/api'
import { offline } from '../../lib/connection'
import { base, post, splitTables, projectUrl, plainText } from './watches'

const { showToast } = useWorkspaceContext()
const { openProject } = useLocalT3(showToast)
const props = defineProps({ watch: Object, connected: Boolean, existing: Array, paused: Boolean })
const emit = defineEmits(['saved', 'close', 'settings', 'expired'])
const w = props.watch
const personal = w?.origin === 'personal'
const uuid = ref(w?.app_uuid || ''), name = ref(w?.name || ''), project = ref(w?.project || '')
const tables = ref(w?.tables.join('、') || ''), apps = ref([])
const { tableInput, focusTables, blurTables } = useTableInput(tables)
const busy = ref(false)
const error = ref(''), directoryError = ref('')
const fetching = ref(false)
const filtered = computed(() => apps.value
  .map(a => ({ value: a.id, label: plainText(a.name) || '未命名应用', disabled: props.existing.some(item => item.origin !== 'personal' && item.app_uuid === a.id) })))
const trialLink = computed(() => projectUrl(project.value))
function failed(e) { if (e.status === 401) emit('expired'); return e.message }
// Keep the draft in this component while the user visits connection settings.
let loadId = 0
watch(() => props.connected, async connected => {
  const id = ++loadId
  if (w) return
  apps.value = []
  directoryError.value = ''
  selectApp('')
  fetching.value = connected
  if (!connected) return
  try {
    const result = await request(base + '/apps')
    if (id !== loadId) return
    apps.value = result
    if (!apps.value.length) directoryError.value = '暂无可选应用'
  } catch (e) {
    if (id === loadId) directoryError.value = /uuid/i.test(e.message) ? '应用目录暂不可用' : failed(e)
  } finally { if (id === loadId) fetching.value = false }
}, { immediate: true })
function selectApp(id) {
  uuid.value = id
  name.value = apps.value.find(a => a.id === id)?.name || ''
}
async function save() {
  if (busy.value) return
  error.value = ''
  if (!/^[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}$/i.test(uuid.value)) { error.value = '请重新选择应用'; return }
  busy.value = true
  try {
    await post('/watches', { origin: w?.origin || 'cloud', selection: w?.selection || '', app_uuid: uuid.value, name: name.value, tables: splitTables(tables.value),
      project: project.value, revision: w?.revision || 0 })
    emit('saved')
  } catch (e) { error.value = failed(e) }
  finally { busy.value = false }
}
</script>

<template>
  <UiDialog v-if="!paused" class="watch-edit" :title="personal ? '关联项目' : w ? '编辑关注' : '新增关注'" :close-disabled="busy"
    @close="emit('close')">
    <form class="field" id="watch-edit" @submit.prevent="save">
      <div class="app-summary">
        <div class="app-heading">
          <span class="app-icon"><HarnessIcon family="yingdao"/></span>
          <div class="app-copy">
            <div class="source-label">
              <strong>{{ w ? plainText(name) || '未命名应用' : '影刀应用' }}</strong>
              <span class="trigger-tag" :class="{ personal }">{{ personal ? '个人触发器' : '云触发器' }}</span>
            </div>
            <p v-if="!w && !connected">连接后选择要关注的应用。</p>
          </div>
          <button v-if="!w && !connected" type="button" class="button compact secondary connect" @click="emit('settings')">
            <WorkspaceIcon name="link"/>连接影刀
          </button>
        </div>
        <template v-if="!w && connected">
          <p v-if="directoryError" class="problem" role="alert">{{ directoryError }}</p>
          <UiSelect v-else id="watch-name" label="选择影刀应用" search-placeholder="搜索应用名称" :model-value="uuid" :options="filtered" :disabled="fetching"
            :placeholder="fetching ? '正在读取…' : '选择应用'" @update:model-value="selectApp" />
        </template>
      </div>
      <div class="heading spaced">
        <label for="watch-path"><WorkspaceIcon name="folder"/>项目目录</label>
        <div v-if="trialLink" class="path-links">
          <a class="trial" :href="trialLink" @click="openProject($event, project)">
            试打开
            <svg aria-hidden="true" width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">
              <path d="M6 3H3a1 1 0 0 0-1 1v9a1 1 0 0 0 1 1h9a1 1 0 0 0 1-1v-3M9 2h5v5m0-5L7 9"/>
            </svg>
          </a>
        </div>
      </div>
      <input id="watch-path" v-model.trim="project" autocomplete="off" spellcheck="false" placeholder="手动填写，如 D:\项目\订单采集" maxlength="500">
      <div class="heading spaced">
        <label for="watch-tables">
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round" aria-hidden="true">
            <rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 9h18M3 14.5h18M10 9v11"/>
          </svg>关联数据表 <small>选填</small>
        </label>
      </div>
      <textarea id="watch-tables" v-model="tableInput" :title="tables" @focus="focusTables" @blur="blurTables" rows="3" placeholder="多个表名用逗号或换行分隔"></textarea>
      <p v-if="error" class="problem" role="alert">{{ error }}</p>
    </form>
    <template #footer>
      <button class="button secondary" :disabled="busy" @click="emit('close')">取消</button>
      <button class="button primary" type="submit" form="watch-edit" :disabled="offline || busy || !uuid || !name">{{ busy ? '保存中…' : '保存' }}</button>
    </template>
  </UiDialog>
</template>

<style scoped>
.watch-edit :deep(.ui-dialog){width:min(528px,100%)}
form { display:grid; gap:8px; min-width:0; grid-template-columns:minmax(0,1fr) }
.app-summary { display:grid; grid-template-columns:minmax(0,1fr); gap:12px; padding:15px; background:#f3faf5; border:1px solid #d8ebde; border-radius:12px }
.app-heading { display:flex; align-items:center; gap:12px }
.app-icon { flex:none; display:grid; place-items:center; width:36px; height:36px; border-radius:10px; background:white; border:1px solid #dfece3 }
.app-copy { flex:1; min-width:0 }
.app-copy p { font-size:13px; line-height:1.5; color:#53665a; margin:3px 0 0 }
.source-label { display:flex; align-items:center; flex-wrap:wrap; gap:5px 8px }
.source-label strong { color:var(--ink); overflow-wrap:anywhere; font-size:15px; font-weight:600 }
.source-label .trigger-tag { border-radius:12px; font-weight:500; padding:2px 8px }
.app-summary .connect { font-size:13px; color:var(--brand-strong); border-color:#b8d9c3; padding:0 11px; font-weight:500 }
.connect .workspace-icon { width:16px; height:16px }
.connect:hover:not(:disabled) { background:#e6f5eb; border-color:#80bd95 }
.heading { display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:4px 8px; position:relative; min-height:29px }
.heading label { display:flex; align-items:center; gap:8px; font-size:15px; color:var(--ink); font-weight:600 }
.heading label svg { color:var(--brand-strong) }
.spaced { margin-top:9px }
.path-links { display:flex; align-items:center; margin-left:auto }
.trial { display:inline-flex; gap:5px; align-items:center; padding:4px 9px; border-radius:7px; background:var(--brand-soft); color:var(--brand-strong); font-size:13px; font-weight:500; line-height:20px; text-decoration:none; white-space:nowrap; cursor:pointer; border:0 }
.trial:hover,.trial:focus-visible { background:#d9f1e1 }
small { color:var(--muted); font-size:12px; font-weight:400 }
#watch-path,#watch-tables { font-family:inherit; font-size:14px }
#watch-tables { min-height:84px; resize:vertical }
#watch-path::placeholder,#watch-tables::placeholder { color:#808b83 }
.problem { color:#b33224; margin:0 }
@media(max-width:510px) {
  .app-summary { padding:12px }
  .app-heading { gap:9px }
  .source-label strong,.heading label { font-size:14px }
  .app-copy p { font-size:12px }
}
@media(max-width:425px) {
  .app-icon { display:none }
  .app-heading { gap:6px }
  .source-label { gap:5px }
  .app-summary .connect { padding:0 8px; font-size:12px; min-height:32px }
}
@media(max-width:359px) {
  .connect .workspace-icon { display:none }
  .source-label .trigger-tag { padding:1px 6px; font-size:11px }
  .heading label { gap:5px }
  .trial { font-size:12px; padding:4px 6px }
  #watch-path,#watch-tables { font-size:13px }
}
</style>

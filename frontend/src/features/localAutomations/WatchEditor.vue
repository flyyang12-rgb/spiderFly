<script setup>
import { useTableInput } from '../../lib/useTableInput'
import { tableLabel } from '../../lib/format'
import { computed, ref, watch } from 'vue'
import UiDialog from '../../components/UiDialog.vue'
import UiSelect from '../../components/UiSelect.vue'
import WorkspaceIcon from '../../components/WorkspaceIcon.vue'
import HarnessIcon from './HarnessIcon.vue'
import { request } from '../../lib/api'
import { offline } from '../../lib/connection'
import { planLabel, base, post, splitTables, projectUrl, plainText } from './watches'
import { useProjectTables } from './useProjectTables'

const props = defineProps({ watch: Object, connected: Boolean, existing: Array, paused: Boolean })
const emit = defineEmits(['saved', 'close', 'settings', 'expired'])
const w = props.watch
const personal = w?.origin === 'personal'
const uuid = ref(w?.app_uuid || ''), name = ref(w?.name || ''), project = ref(w?.project || '')
const tables = ref(w?.tables.join('、') || ''), apps = ref([])
const { tableInput, focusTables, blurTables } = useTableInput(tables)
const busy = ref(false), picker = ref(null)
const error = ref(''), directoryError = ref('')
const { checking, needsFolder, note, suggestion, preview, manualInput, apply, filesPicked } =
  useProjectTables(project, tables, failed)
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
  if (busy.value || checking.value || preview.value) return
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
  <UiDialog v-if="!paused" class="watch-edit" :title="personal ? '关联项目' : w ? '编辑关注' : '新增关注'" :inert="!!preview" :close-disabled="busy"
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
        <label for="watch-path"><WorkspaceIcon name="folder"/>Codex 项目目录</label>
        <div v-if="trialLink" class="path-links">
          <a class="trial" :href="trialLink" aria-describedby="trial-tip">
            试打开
            <svg aria-hidden="true" width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">
              <path d="M6 3H3a1 1 0 0 0-1 1v9a1 1 0 0 0 1 1h9a1 1 0 0 0 1-1v-3M9 2h5v5m0-5L7 9"/>
            </svg>
          </a>
          <span class="hint trial-tip" id="trial-tip" role="tooltip">打开 Codex 时，浏览器可能显示“ChatGPT”。</span>
        </div>
      </div>
      <input id="watch-path" v-model.trim="project" autocomplete="off" spellcheck="false" placeholder="手动填写，如 D:\项目\订单采集" maxlength="500">
      <div class="heading spaced">
        <label for="watch-tables">
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round" aria-hidden="true">
            <rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 9h18M3 14.5h18M10 9v11"/>
          </svg>关联数据表 <small>选填</small>
        </label>
        <small v-if="checking" role="status">识别中…</small>
        <button v-else-if="needsFolder" class="recognize" type="button" :disabled="busy" @click="picker.click()">选择文件夹</button>
        <button v-else-if="suggestion" class="recognize" type="button" aria-haspopup="dialog" @click="preview = suggestion">查看识别结果</button>
        <small v-else-if="note" role="status">{{ note }}</small>
      </div>
      <textarea id="watch-tables" v-model="tableInput" :title="tables" @focus="focusTables" @blur="blurTables" rows="3" placeholder="填好项目目录后自动识别，也可手填" @input="manualInput"></textarea>
      <small v-if="needsFolder && note" role="status">{{ note }}</small>
      <input :key="project" ref="picker" type="file" hidden tabindex="-1" webkitdirectory multiple @change="filesPicked">
      <p v-if="error" class="problem" role="alert">{{ error }}</p>
      <div v-if="w" class="watch-schedule">
        <strong><WorkspaceIcon name="calendar"/>定时计划</strong><small>由影刀管理</small>
        <span>{{ w.plans.map(planLabel).join('、') || w.plan_error || '暂无计划记录' }}</span>
      </div>
    </form>
    <template #footer>
      <button class="button secondary" :disabled="busy" @click="emit('close')">取消</button>
      <button class="button primary" type="submit" form="watch-edit" :disabled="offline || busy || checking || !uuid || !name">{{ busy ? '保存中…' : '保存' }}</button>
    </template>
  </UiDialog>
  <UiDialog v-if="preview" class="recognition-dialog" title="识别结果" @close="preview = null">
    <div class="description-preview" aria-live="polite">
      <p :title="preview.tables.join('、')">{{ tableLabel(preview.tables, '\n') }}</p><small>来自 {{ preview.source }}{{ preview.partial ? '，请核对表名是否完整' : '' }}</small>
    </div>
    <template #footer>
      <button class="button secondary" @click="preview = null">保留原文</button>
      <button class="button primary" @click="apply(preview)">采用表名</button>
    </template>
  </UiDialog>
</template>

<style scoped>
.watch-schedule {display:grid;grid-template-columns:1fr auto;gap:7px;font-size:14px}
.watch-schedule strong {display:flex;align-items:center;gap:8px}
.watch-schedule svg {color:var(--brand-strong)}
.watch-schedule span {grid-column:1/-1;padding:10px 12px;background:var(--surface-subtle);border-radius:8px;overflow-wrap:anywhere}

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
.trial,.recognize { display:inline-flex; gap:5px; align-items:center; padding:4px 9px; border-radius:7px; background:var(--brand-soft); color:var(--brand-strong); font-size:13px; font-weight:500; line-height:20px; text-decoration:none; white-space:nowrap; cursor:pointer; border:0 }
.trial:hover,.trial:focus-visible,.recognize:hover:enabled { background:#d9f1e1 }
.trial-tip { display:none }
.trial:hover + .trial-tip,.trial:focus-visible + .trial-tip { display:block }
small { color:var(--muted); font-size:12px; font-weight:400 }
#watch-path,#watch-tables { font-family:inherit; font-size:14px }
#watch-tables { min-height:84px; resize:vertical }
#watch-path::placeholder,#watch-tables::placeholder { color:#808b83 }
.problem { color:#b33224; margin:0 }
input[hidden] { display:none }
.hint { position:absolute; z-index:2; right:0; bottom:calc(100% + 7px); pointer-events:none; width:max-content; max-width:100%; padding:7px 11px; border-radius:6px; background:#242d27; color:white; font-weight:400; font-size:var(--workspace-caption); line-height:1.6; box-shadow:0 4px 14px #152c1b24; }
.recognize:disabled { background:#f1f4f2; color:#748077; opacity:1; cursor:default }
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
  .trial,.recognize { font-size:12px; padding:4px 6px }
  #watch-path,#watch-tables { font-size:13px }
}
.recognition-dialog :deep(.ui-dialog) { width:min(440px,100%) }
.description-preview { display:grid; gap:12px; overflow-wrap:anywhere }
.description-preview p { margin:0; white-space:pre-wrap }
</style>

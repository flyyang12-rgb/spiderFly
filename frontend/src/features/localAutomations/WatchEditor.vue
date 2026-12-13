<script setup>
import { computed, onMounted, ref, watch } from 'vue'
import UiDialog from '../../components/UiDialog.vue'
import UiSelect from '../../components/UiSelect.vue'
import HarnessIcon from './HarnessIcon.vue'
import { request } from '../../lib/api'
import { offline } from '../../lib/connection'
import { base, post, splitTables, projectUrl, plainText } from './watches'
import { folderTables } from './folderTables'

const props = defineProps({ watch: Object, connected: Boolean, existing: Array, paused: Boolean })
const emit = defineEmits(['saved', 'close', 'settings', 'expired'])
const w = props.watch
const personal = w?.origin === 'personal'
const uuid = ref(w?.app_uuid || ''), name = ref(w?.name || ''), project = ref(w?.project || '')
const tables = ref(w?.tables.join('、') || ''), apps = ref([]), projects = ref([])
const manual = ref(false), typing = ref(true), busy = ref(false)
const error = ref(''), directoryError = ref(''), preview = ref(null), help = ref(false), picker = ref(null)
const fetching = ref(false)
const filtered = computed(() => apps.value
  .map(a => ({ value: a.id, label: plainText(a.name) || '未命名应用', disabled: props.existing.some(item => item.origin !== 'personal' && item.app_uuid === a.id) })))
const paths = computed(() => projects.value.map(path => ({ value: path, label: path })))
const trialLink = computed(() => projectUrl(project.value))
const known = computed(() => projects.value.includes(project.value))
function failed(e) { if (e.status === 401) emit('expired'); return e.message }
onMounted(() => {
  request(base + '/projects').then(paths => {
    projects.value = paths
    if (paths.length && (!project.value || known.value)) typing.value = false
  }).catch(failed)
})
// Keep the draft in this component while the user visits connection settings.
let loadId = 0
watch(() => props.connected, async connected => {
  const id = ++loadId
  if (w) return
  apps.value = []
  directoryError.value = ''
  if (!connected && !manual.value) selectApp('')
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
function changeMode() {
  manual.value = !manual.value
  error.value = ''
  selectApp('')
}
// Only accept a single unambiguous application reference. Never store the link.
function pasteApp(event) {
  const text = event.clipboardData?.getData('text/plain') || ''
  const matches = [...new Set(text.toLowerCase().match(/\b[\da-f]{8}-(?:[\da-f]{4}-){3}[\da-f]{12}\b/g) || [])]
  uuid.value = matches.length === 1 ? matches[0] : ''
  error.value = uuid.value ? '' : '无法识别应用链接'
}
function recognize() {
  help.value = false
  if (known.value) runPreview(() => post('/recognize', { project: project.value }))
  else picker.value.click()
}
function filesPicked(event) {
  const files = Array.from(event.target.files)
  event.target.value = ''
  if (files.length) runPreview(() => folderTables(files, project.value))
}
async function runPreview(action) {
  preview.value = { message: '正在识别…' }
  const pending = preview.value
  try {
    const result = await action()
    if (pending !== preview.value) return
    const list = result.tables
    const old = splitTables(tables.value)
    if (!list.length) preview.value = { message: result.partial ? '未识别到数据表，可手动填写' : '项目已注明不涉及数据表' }
    else if (old.length === list.length && list.every(t => old.includes(t))) preview.value = { message: '表名无变化' }
    else preview.value = result
  } catch (e) { if (preview.value === pending) preview.value = { message: failed(e) } }
}
async function save() {
  if (busy.value || preview.value) return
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
    @keydown.esc.capture="e => { if (help) { e.stopPropagation(); help = false } }" @close="emit('close')">
    <form class="field" id="watch-edit" @submit.prevent="save">
      <div v-if="w" class="app-summary">
        <HarnessIcon family="yingdao" />
        <strong>{{ plainText(name) || '未命名应用' }}</strong>
        <span class="trigger-tag" :class="{ personal }">{{ personal ? '个人触发器' : '云触发器' }}</span>
      </div>
      <template v-else>
        <div class="heading">
          <div class="source-label"><label for="watch-name">影刀应用</label>
            <span class="trigger-tag">云触发器</span>
          </div>
          <button v-if="!fetching" class="flat" type="button" @click="changeMode">{{ manual ? (connected ? '从目录选择' : '返回') : '手动添加' }}</button>
        </div>
        <template v-if="manual">
          <input id="watch-name" v-model.trim="name" required maxlength="200" placeholder="应用名称">
          <input aria-label="应用链接" autocomplete="off" @input="$event.target.value = ''; uuid = ''" placeholder="粘贴应用链接" :value="uuid ? '已识别应用' : ''" @paste.prevent="pasteApp">
          <button v-if="!connected" type="button" class="flat connect" @click="emit('settings')">连接影刀</button>
        </template>
        <button v-else-if="!connected" id="watch-name" type="button" class="button secondary" @click="emit('settings')">连接影刀</button>
        <p v-else-if="directoryError" class="problem" role="alert">{{ directoryError }}</p>
        <UiSelect v-else id="watch-name" label="选择影刀应用" search-placeholder="搜索应用名称" :model-value="uuid" :options="filtered" :disabled="fetching"
          :placeholder="fetching ? '正在读取…' : '选择应用'" @update:model-value="selectApp" />
      </template>
      <div class="heading spaced"><label for="watch-path">Codex 项目目录</label>
        <div class="path-links">
          <button v-if="paths.length" class="flat" type="button" @click="typing = !typing">{{ typing ? '最近项目' : '手动填写' }}</button>
          <a v-if="trialLink" class="trial" :href="trialLink" aria-describedby="trial-tip">
            试打开
            <svg aria-hidden="true" width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round">
              <path d="M6 3H3a1 1 0 0 0-1 1v9a1 1 0 0 0 1 1h9a1 1 0 0 0 1-1v-3M9 2h5v5m0-5L7 9"/>
            </svg>
          </a>
          <span v-if="trialLink" class="hint trial-tip" id="trial-tip" role="tooltip">打开 Codex 时，浏览器可能显示“ChatGPT”。</span>
        </div>
      </div>
      <input v-if="typing" id="watch-path" v-model.trim="project" placeholder="例如 D:\项目\订单采集" maxlength="500">
      <UiSelect v-else id="watch-path" search-placeholder="搜索项目目录" v-model="project" label="Codex 项目目录" :options="paths" placeholder="选择项目文件夹" />
      <div class="heading spaced">
        <label for="watch-tables">关联数据表 <small>选填</small></label>
        <button class="recognize" type="button" :disabled="!project || offline || busy" aria-haspopup="dialog"
          aria-describedby="table-help" @pointerenter="e => help = e.pointerType === 'mouse'" @pointerleave="help = false"
          @focus="e => help = e.currentTarget.matches(':focus-visible')" @blur="help = false" @click="recognize">{{ tables.trim() ? '重新识别' : '识别' }}</button>
        <span v-show="help" id="table-help" class="hint" role="tooltip">{{ known ? '' : '选择本机项目文件夹。' }}采用后替换表名。</span>
      </div>
      <textarea id="watch-tables" v-model="tables" rows="3" placeholder="多张表用顿号或换行分隔"></textarea>
      <input ref="picker" type="file" hidden tabindex="-1" webkitdirectory multiple @change="filesPicked">
      <p v-if="error" class="problem" role="alert">{{ error }}</p>
    </form>
    <template #footer>
      <button class="button secondary" :disabled="busy" @click="emit('close')">取消</button>
      <button class="button primary" type="submit" form="watch-edit" :disabled="offline || busy || !uuid || !name">{{ busy ? '保存中…' : '保存' }}</button>
    </template>
  </UiDialog>
  <UiDialog v-if="preview" class="recognition-dialog" title="识别结果" @close="preview = null">
    <div class="description-preview" aria-live="polite">
      <p v-if="preview.message">{{ preview.message }}</p>
      <template v-else><p>{{ preview.tables.join('\n') }}</p><small>来自 {{ preview.source }}{{ preview.partial ? '，请核对表名是否完整' : '' }}</small></template>
    </div>
    <template #footer>
      <button class="button secondary" @click="preview = null">{{ preview.tables ? '保留原文' : '关闭' }}</button>
      <button v-if="preview.tables" class="button primary" @click="tables = preview.tables.join('、'); preview = null">采用表名</button>
    </template>
  </UiDialog>
</template>

<style scoped>
.watch-edit :deep(.ui-dialog){width:min(520px,100%)}
form { display:grid; gap:8px; min-width:0; grid-template-columns:minmax(0,1fr) }
.app-summary { display:flex; align-items:center; gap:9px; padding:13px 14px; background:var(--surface-subtle); border-radius:10px }
.app-summary strong { flex:1; min-width:0; color:var(--ink); overflow-wrap:anywhere; font-weight:500 }
.heading { display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:4px 8px; position:relative; font-weight:500; min-height:30px }
.source-label { display:flex; align-items:center; gap:8px }
.spaced { margin-top:10px }
.connect { justify-self:start; padding:0 }
.path-links { display:flex; align-items:center; margin-left:auto; gap:14px }
.path-links button { color:var(--muted); padding:4px 0 }
.path-links button:hover { color:var(--brand-strong) }
.trial { display:inline-flex; gap:5px; align-items:center; padding:4px 10px; border-radius:6px; background:var(--brand-soft); color:var(--brand-strong); font-size:var(--workspace-caption); text-decoration:none; white-space:nowrap }
.trial:hover,.trial:focus-visible { background:#d9f1e1 }
.trial-tip { display:none }
.trial:hover + .trial-tip,.trial:focus-visible + .trial-tip { display:block }
.flat { border:none; color:var(--brand-strong); background:none; font-size:var(--workspace-caption); cursor:pointer }
small { color:var(--muted); font-size:var(--workspace-caption); font-weight:400; margin-left:4px }
#watch-tables { font-family:inherit; min-height:80px }
.problem { color:#b33224; margin:0 }
input[hidden] { display:none }
.hint { position:absolute; z-index:2; right:0; bottom:calc(100% + 7px); pointer-events:none; width:max-content; max-width:100%; padding:7px 11px; border-radius:6px; background:#242d27; color:white; font-weight:400; font-size:var(--workspace-caption); line-height:1.6; box-shadow:0 4px 14px #152c1b24; }
.recognize { border:1px solid currentColor; border-radius:6px; padding:4px 10px; font-weight:600; color:var(--brand-strong); background:transparent; cursor:pointer; font-size:var(--workspace-caption) }
.recognize:hover:enabled { background:var(--surface-subtle) }
.recognize:disabled { opacity:.55; cursor:default }
.recognition-dialog :deep(.ui-dialog) { width:min(440px,100%) }
.description-preview { display:grid; gap:12px; overflow-wrap:anywhere }
.description-preview p { margin:0; white-space:pre-wrap }
</style>

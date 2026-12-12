<script setup>
import { computed, onMounted, ref } from 'vue'
import ProgramPanel from './ProgramPanel.vue'
import VersionFold from './VersionFold.vue'
import UiSelect from '../../components/UiSelect.vue'
import { request } from '../../lib/api.js'
import { offline } from '../../lib/connection.js'
import { formatTime } from '../../lib/format.js'

const props = defineProps({ task: { type: Object, required: true } })
const emit = defineEmits(['reviewing', 'publishing', 'updated', 'unauthorized'])
const url = '/tasks/' + props.task.id + '/project-versions'
const picker = ref(null)
const active = ref(null)
const historyOpen = ref(false)
const file = ref(null)
const restore = ref(null)
const preview = ref(null)
const entries = ref([])
const entry = ref('')
const phase = ref('')
const error = ref('')
const notice = ref('')
const reviewing = computed(() => !!file.value || !!restore.value)
const options = computed(() => entries.value.map(value => ({ value, label: value })))

function report(reason) {
  if (reason.status === 401) emit('unauthorized')
  else error.value = reason.message || '操作未完成，请重新打开编辑页核对版本'
}

async function load() {
  phase.value = 'loading'
  error.value = ''
  try {
    const data = await request(url)
    if (data.version !== props.task.version) throw new Error('任务已变化，请重新打开编辑页')
    active.value = data
  } catch (reason) {
    report(reason)
  } finally {
    phase.value = ''
  }
}
onMounted(load)

function reset() {
  file.value = restore.value = preview.value = null
  entries.value = []
  entry.value = notice.value = error.value = ''
  emit('reviewing', false)
}

function choose(event) {
  const chosen = event.target.files[0]
  event.target.value = ''
  if (!chosen || phase.value) return
  reset()
  historyOpen.value = false
  if (!/\.zip$/i.test(chosen.name) || !chosen.size || chosen.size > 50 * 1024 * 1024) {
    error.value = '请选择不超过 50 MB 的非空 ZIP 项目包'
    return
  }
  file.value = chosen
  inspect()
}

function rollback(row) {
  reset()
  historyOpen.value = false
  restore.value = row.sequence
  inspect()
}

function payload() {
  const body = new FormData()
  body.set('version', active.value.version)
  body.set('base', active.value.digest)
  if (restore.value) body.set('restore', restore.value)
  else body.set('project_archive', file.value)
  if (entry.value) body.set('entry', entry.value)
  return body
}

async function inspect(selected = '') {
  if (phase.value) return
  emit('reviewing', true)
  error.value = ''
  preview.value = null
  entry.value = selected
  phase.value = 'checking'
  try {
    const data = await request(url + '/preview', { method: 'POST', body: payload() })
    entries.value = data.entries
    entry.value = data.entry
    if (data.confirmation) preview.value = data
  } catch (reason) {
    report(reason)
  } finally {
    phase.value = ''
  }
}

async function publish() {
  if (!preview.value || phase.value || offline.value) return
  phase.value = 'publishing'
  error.value = ''
  emit('publishing', true)
  try {
    const body = payload()
    body.set('confirmation', preview.value.confirmation)
    const result = await request(url + '/publish', { method: 'POST', body })
    const previous = restore.value
    reset()
    active.value = result
    notice.value = (previous ? '已将 v' + previous + ' 恢复为 v' : '已更新至 v') + result.sequence + '，未触发运行'
    emit('updated', result)
    await load()
  } catch (reason) {
    report(reason)
    preview.value = null
  } finally {
    phase.value = ''
    emit('publishing', false)
  }
}
</script>

<template>
  <ProgramPanel class="project-versions" project :filename="active?.entry || task.project_entry" :version="active?.sequence"
    :action="active && !reviewing ? '更换项目包' : ''" :disabled="!!phase || offline" @action="picker.click()">
    <template #state><span class="state">{{ phase === 'loading' ? '读取中…' : '暂不可用' }}</span></template>
    <input ref="picker" type="file" accept=".zip" hidden aria-label="选择完整项目 ZIP" @change="choose" />
    <p v-if="notice" role="status" class="version-message">{{ notice }}</p>
    <div v-if="reviewing" class="review">
      <strong>{{ restore ? '回退到 v' + restore : file.name }}</strong>
      <p v-if="preview">共 {{ preview.file_count }} 个文件，含 {{ preview.python_count }} 个 Python 文件</p>
      <label v-if="entries.length > 1" class="field"><span>新项目入口</span>
        <UiSelect label="新项目入口" :model-value="entry" :options="options" :disabled="!!phase"
          placeholder="选择 Python 入口" @update:model-value="inspect" />
      </label>
      <p v-else-if="preview">入口　<code>{{ preview.entry }}</code></p>
      <template v-if="preview">
        <details v-if="preview.requirements.length">
          <summary>{{ preview.requirements.length }} 项依赖</summary>
          <code v-for="line in preview.requirements" :key="line">{{ line }}</code>
        </details>
        <p v-if="preview.description" class="preview-description">{{ preview.description }}</p>
        <p v-if="preview.description_notice" class="review-note">{{ preview.description_notice }}</p>
        <p class="review-note">将整包替换为 v{{ preview.sequence }}，不会立即运行。其他修改需另行保存。</p>
      </template>
      <p v-if="phase" role="status">{{ phase === 'checking' ? '正在检查项目包…' : '正在准备环境…' }}</p>
      <p v-if="error" role="alert">{{ error }}</p>
      <div class="confirm">
        <button type="button" class="button secondary compact" :disabled="!!phase" @click="reset">{{ restore ? '取消回退' : '放弃更换' }}</button>
        <button v-if="preview" type="button" class="button primary compact" :disabled="!!phase || offline" @click="publish">
          {{ restore ? '确认回退' : '确认更新' }}
        </button>
      </div>
    </div>
    <template v-else>
      <p v-if="error" class="version-message" role="alert">{{ error }}</p>
      <button v-if="!phase && !active?.versions" type="button" class="link retry" @click="load">重新读取</button>
      <VersionFold v-if="active?.versions" v-model="historyOpen" class="version-section" label="历史版本"
        :count="active.versions.length" :disabled="!!phase">
        <div class="history">
          <div v-for="row in active.versions" :key="row.sequence" class="history-row">
            <div>
              <div class="identity">
                <strong>v{{ row.sequence }}</strong>
                <span v-if="row.current" class="current">使用中</span>
                <span v-if="row.restored_from">恢复自 v{{ row.restored_from }}</span>
                <time :datetime="row.created_at">{{ formatTime(row.created_at) }}</time>
              </div>
              <code>{{ row.entry || '未记录入口' }}</code>
            </div>
            <template v-if="!row.current">
              <button v-if="row.restorable" type="button" class="link" :disabled="offline" @click="rollback(row)">回退到 v{{ row.sequence }}</button>
              <span v-else>{{ row.available ? '与当前相同' : '不可回退' }}</span>
            </template>
          </div>
        </div>
      </VersionFold>
    </template>
  </ProgramPanel>
</template>

<style scoped>
.preview-description { white-space: pre-line; overflow-wrap: anywhere; color: var(--ink); line-height: 1.65; }
.review, .history-row { border-top: 1px solid var(--border-soft); color: var(--muted); }
.state, .identity { color: var(--muted); font-size: 12px; }
.review { display: grid; grid-template-columns: minmax(0, 1fr); gap: 10px; padding: 16px; }
strong { color: var(--ink); font-size: 14px; }
p { margin: 0; }
.review-note { border-left: 2px solid #a6cbb3; padding-left: 10px; }
summary { cursor: pointer; color: var(--brand-strong); }
code { font: 13px/1.6 Consolas, monospace; }
details code { display: block; }
.confirm, .history-row, .identity { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; }
.confirm { justify-content: flex-end; margin-top: 4px; }
.history { max-height: 252px; overflow: auto; scrollbar-width: thin; }
.history-row { justify-content: space-between; padding: 12px 2px; }
.history-row > div { min-width: 0; }
.identity { margin-bottom: 4px; }
.current { color: var(--brand-strong); background: var(--brand-soft); border-radius: 6px; padding: 1px 7px; }
.link { background: var(--surface); color: var(--brand-strong); border: 1px solid var(--border); border-radius: 7px; padding: 5px 9px; cursor: pointer; }
.link:hover:not(:disabled) { background: var(--brand-soft); }
.link:disabled { opacity: .55; cursor: not-allowed; }
.retry { margin: 0 16px 12px; }
</style>

<script setup>
import { buildT3DebugPrompt, hasValidAnalysis, useLocalT3 } from '../../lib/localT3'
import { computed, defineAsyncComponent, onUnmounted, ref, watch } from 'vue'
import { useWorkspaceContext } from '../../workspace/context'
import UiDialog from '../../components/UiDialog.vue'
import WatchEditor from './WatchEditor.vue'
import AutomationSettings from './AutomationSettings.vue'
import { watchDebugDetails, dailyLogPage, runLogs, post, copyText } from './watches'

const AutomationDetail = defineAsyncComponent(() => import('./AutomationDetail.vue'))
const props = defineProps({ sources: { type: Object, required: true } })
const emit = defineEmits(['created'])
const { rows, today, cloud } = props.sources
const { handleSessionExpired, showToast } = useWorkspaceContext()
const { ready, debugProject, openProject } = useLocalT3(showToast)
const { watches, connected, load, setupMode, configuring, setupDownloaded } = cloud
const selectedKey = ref(''), editing = ref(null), modal = ref(''), copying = ref(false), fallback = ref(null)
let disposed = false
onUnmounted(() => { disposed = true })

const initialJob = ref('')
function open(key, job = '') {
  initialJob.value = job
  selectedKey.value = key
}
const selected = computed(() => rows.value.find(r => r.key === selectedKey.value))
let waitingForThread = null
watch(selectedKey, () => { waitingForThread = null })
watch(selected, row => {
  const run = row?.watch?.latest
  if (!waitingForThread || !run) return
  if (waitingForThread.job !== run.job_uuid || waitingForThread.started !== run.started ||
      waitingForThread.revision !== row.watch.revision || waitingForThread.day !== today.day) {
    waitingForThread = null
  } else if (run.maintenance?.has_thread && !copying.value) {
    waitingForThread = null
    openFailure(row, run, null, true)
  }
})
watch(selected, value => { if (!value) selectedKey.value = '' })
watch(watches, rows => {
  if (editing.value?.origin === 'personal' && !rows.some(item => item.id === editing.value.id)) {
    close()
    showToast('error', '影刀账号或触发器已变更，请重新选择')
  }
})
function edit(w = null) {
  selectedKey.value = ''
  editing.value = w
  modal.value = 'editor'
}
function close() {
  if (modal.value === 'connect') { modal.value = 'editor'; return }
  modal.value = ''
  editing.value = null
}
async function updated() {
  const created = modal.value === 'editor' && !editing.value
  close()
  if (created) emit('created')
  await load()
}
async function remove(w) {
  try {
    await post('/' + w.id + '/remove')
    selectedKey.value = ''
    await load()
  } catch(e) {
    if (e.status === 401) handleSessionExpired()
    else showToast('error', e.message)
  }
}
async function openFailure(row, run = row.watch.latest, loadedLogs = null, openOnly = false) {
  if (copying.value) return
  const day = today.day
  const projectPath = row.watch.project
  const useT3 = ready(projectPath)
  const originalKey = selectedKey.value
  copying.value = true
  const hint = row.today?.recovery ? '' : row.today?.hint
  let logs = loadedLogs || []
  let details = watchDebugDetails(row.watch, run, logs, hint)
  try {
    if (useT3 && row.watch.can_debug_cloud && row.watch.origin !== 'personal' && run?.state === 'failed' &&
        run.maintenance?.label !== '已停止' && (run.maintenance?.label !== '需人工处理' || run.maintenance.has_thread) &&
        run.started && (run.job_uuid === row.watch.latest?.job_uuid || run.maintenance?.has_thread)) {
      const request = { job: run.job_uuid, started: run.started, revision: row.watch.revision }
      const toast = (type, message) => showToast(type, message, '', { target: document.querySelector('dialog[open]') })
      try {
        const result = await post('/' + row.watch.id + '/maintenance/debug', {
          ...request, open_only: openOnly || !!run.maintenance?.has_thread,
        })
        if (disposed || originalKey !== selectedKey.value || day !== today.day) return
        waitingForThread = result.opened ? null : { ...request, day }
        if (!result.opened) toast('success', '维护已排队，对话就绪后自动打开')
      } catch (e) {
        if (e.status === 401) handleSessionExpired()
        else if (!disposed) toast('error', e.message)
      }
      if (!disposed) await load()
      return
    }
    if (!logs.length && !hasValidAnalysis(details.analysis)) {
      try {
        const result = await runLogs(row.watch.id, run.job_uuid)
        if (result.scoped && result.started !== (run.started || run.triggered)) {
          showToast('error', '运行已更新，请重新查看日志')
          await load()
          return
        }
        logs = dailyLogPage(result, row.watch.origin === 'personal', day).logs
        details = watchDebugDetails(row.watch, run, logs, hint)
      } catch (e) {
        if (e.status === 401) { handleSessionExpired(); return }
        if (e.status === 409) { showToast('error', e.message); await load(); return }
      }
    }
    if (disposed || day !== today.day || !rows.value.some(item => item.key === row.key)) return
    if (row.watch.can_maintain && run?.job_uuid) {
      try {
        await post('/' + row.watch.id + '/maintenance/manual-check', {
          job: run.job_uuid, started: run.started || run.triggered,
        })
      } catch (e) {
        if (e.status === 401) handleSessionExpired()
        else showToast('error', e.message, '', { target: document.querySelector('dialog[open]') })
        await load()
        return
      }
    }
    const url = row.link.url
    if (useT3) {
      const active = () => !disposed && originalKey === selectedKey.value && day === today.day
      if (!active()) return
      await debugProject(projectPath, details, {
        active,
        close: () => { selectedKey.value = '' },
        manual: prompt => {
          selectedKey.value = ''
          fallback.value = { text: prompt }
        },
      })
      return
    }
    const text = buildT3DebugPrompt(url ? projectPath : '', details)
    const copied = await copyText(text)
    if (disposed) return
    selectedKey.value = ''
    if (!copied) { fallback.value = { text, url, projectPath }; return }
    showToast('success', url ? '已复制排错指令，正在打开 Codex' : '已复制排错指令')
    if (url) window.location.href = url
  } finally { copying.value = false }
}

defineExpose({ open, edit, settings: () => { modal.value = 'settings' }, copying, openFailure })
</script>

<template>
  <Teleport to="body">
    <AutomationDetail v-if="selected" :key="selected.key + today.day + initialJob" :row="selected" :initial-job="initialJob" :copying="copying"
      @close="selectedKey=''" @edit="edit" @remove="remove" @open="openFailure" @refresh="load()" @expired="handleSessionExpired"/>
    <WatchEditor v-if="modal==='editor' || modal==='connect'" :paused="modal==='connect'" :watch="editing" :connected="connected" :existing="watches"
      @close="close" @settings="modal='connect'" @saved="updated" @expired="handleSessionExpired"/>
    <AutomationSettings v-if="modal==='settings' || modal==='connect'" :connected="connected"
      :setup-mode="setupMode" :cloud-only="modal==='connect'" :configuring="configuring"
      @download="setupDownloaded" @close="close" @updated="updated" @expired="handleSessionExpired" />
    <UiDialog v-if="fallback" title="复制异常信息" @close="fallback=null">
      <label class="field">浏览器未允许自动复制，请手动复制<textarea :value="fallback.text" readonly rows="8" @focus="$event.target.select()"></textarea></label>
      <template #footer><button class="button secondary" @click="fallback=null">关闭</button>
        <a v-if="fallback.url" class="button primary" :href="fallback.url" @click="openProject($event, fallback.projectPath)">打开项目</a></template>
    </UiDialog>
  </Teleport>
</template>

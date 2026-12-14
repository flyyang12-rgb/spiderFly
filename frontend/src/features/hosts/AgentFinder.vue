<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'
import WorkspaceIcon from '../../components/WorkspaceIcon.vue'
import { copyText } from '../localAutomations/watches'

defineEmits(['close'])
const dialog = ref(null)
const copyStatus = ref('')
let copyTimer
const installerName = '安装并接入Agent.bat'
const installerSearch = 'search-ms:query=' + encodeURIComponent(`System.FileName:="${installerName}"`) + '&crumb=location:shell%3AMyComputerFolder'
const folderPicker = ref(null)
const foundPaths = ref(null)
function findInstallerFiles(event) {
  const input = event.target
  foundPaths.value = Array.from(input.files)
    .filter(file => file.name.toLowerCase() === installerName.toLowerCase() || /^SpiderFlyAgent(?:[- .(（].*)?\.zip$/i.test(file.name))
    .map(file => file.webkitRelativePath)
    .sort()
  input.value = ''
}

async function copyName() {
  const copied = await copyText(installerName)
  copyStatus.value = copied ? '已复制' : '请手动复制'
  clearTimeout(copyTimer)
  copyTimer = setTimeout(() => { copyStatus.value = '' }, 1800)
}

onMounted(() => dialog.value.showModal())
onBeforeUnmount(() => {
  clearTimeout(copyTimer)
  dialog.value?.close()
})
</script>

<template>
  <dialog ref="dialog" class="finder ui-dialog" aria-labelledby="finder-title"
    @click.self="dialog.close()" @close="$emit('close')">
    <div class="finder-panel">
      <header>
        <h2 id="finder-title">查找接入程序</h2>
        <button type="button" aria-label="关闭" class="modal-close" @click="dialog.close()">×</button>
      </header>
      <div class="finder-body">
        <div class="finder-file">
          <span class="file-icon" aria-hidden="true">
            <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">
              <rect x="2" y="4" width="20" height="16" rx="3" />
              <path d="m6.5 9 3 3-3 3m6 0h5" />
            </svg>
          </span>
          <span class="finder-name">{{ installerName }}</span>
          <button type="button" class="copy-name" title="复制文件名" aria-label="复制文件名" @click="copyName">
            <span v-if="copyStatus" role="status">{{ copyStatus }}</span>
            <WorkspaceIcon v-else name="copy" />
          </button>
        </div>
        <div class="finder-actions">
          <a class="button primary" :href="installerSearch">
            <WorkspaceIcon name="search" />Windows 搜索
          </a>
          <button type="button" class="button secondary" @click="folderPicker.click()">
            <WorkspaceIcon name="folder" />选择文件夹
          </button>
          <input ref="folderPicker" type="file" webkitdirectory multiple hidden @change="findInstallerFiles" />
        </div>
        <div v-if="foundPaths" class="finder-results" role="status">
          <p>{{ foundPaths.length ? '找到 ' + foundPaths.length + ' 个文件' : '未找到接入程序或安装包' }}</p>
          <ul v-if="foundPaths.length">
            <li v-for="path in foundPaths" :key="path"><WorkspaceIcon name="folder" /><code>{{ path }}</code></li>
          </ul>
        </div>
        <a class="finder-download" href="/api/hosts/agent-download" download>
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
            <path d="M12 3v12m-5-5 5 5 5-5M4 16v3a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-3" />
          </svg>重新下载
        </a>
      </div>
    </div>
  </dialog>
</template>

<style scoped>
.finder {
  width: min(442px, calc(100vw - 28px)); max-width: none; max-height: calc(100dvh - 32px);
  padding: 0; border: 0; border-radius: 16px; color: var(--ink); background: var(--surface);
  box-shadow: 0 20px 72px #142c1c2b; overscroll-behavior: contain;
}
.finder::backdrop { background: rgba(23,38,29,.32); backdrop-filter: blur(3px); }
.finder-panel { padding: 22px 24px 18px; }
.finder header, .finder-file, .finder-download, .finder-results li { display: flex; align-items: center; }
.finder header { justify-content: space-between; margin-bottom: 18px; }
.finder h2 { margin: 0; font-size: 20px; font-weight: 600; }
.finder button:focus-visible, .finder a:focus-visible { outline: 2px solid var(--brand); outline-offset: 2px; }
.finder-file { gap: 12px; background: #f5f8f6; padding: 12px; border-radius: 10px; }
.file-icon, .copy-name { display: grid; place-items: center; color: var(--brand-strong); border-radius: 8px; flex: none; }
.file-icon { width: 38px; height: 38px; background: #e1f3e7; }
.finder-name { font-size: 15px; font-weight: 500; overflow-wrap: anywhere; user-select: all; }
.copy-name { margin-left: auto; min-width: 32px; padding: 4px; height: 32px; border: 0; background: none; color: var(--muted); cursor: pointer; font-size: 12px; }
.copy-name:hover { color: var(--brand-strong); background: var(--brand-soft); }
.finder-actions { display: grid; grid-template-columns: repeat(2, minmax(0,1fr)); gap: 12px; margin-top: 20px; }
.finder-actions .button { gap: 7px; padding: 0 8px; font-size: 14px; text-decoration: none; }
.finder-download { width: fit-content; margin: 16px auto 0; gap: 6px; font-size: 13px; color: var(--brand-strong); text-decoration: none; padding: 3px 6px; }
.finder-download:hover { text-decoration: underline; }
.finder-results { margin-top: 18px; font-size: 13px; color: var(--muted); }
.finder-results ul { margin: 8px 0 0; padding: 0; list-style: none; }
.finder-results li { align-items: flex-start; gap: 8px; padding: 9px 0; color: var(--text); border-top: 1px solid var(--border-soft); }
.finder-results code { overflow-wrap: anywhere; user-select: all; }
.finder-results svg { width: 16px; height: 16px; margin-top: 2px; color: var(--muted); }
@media (max-width: 400px) {
  .finder-panel { padding: 16px; }
  .finder-file { padding: 10px; gap: 8px; }
  .finder-actions { gap: 8px; }
  .finder-actions .button { gap: 4px; font-size: 13px; padding: 0 4px; }
  .finder-name { font-size: 14px; }
}
</style>

<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { offline } from '../../lib/connection.js'
import { useWorkspaceContext } from '../../workspace/context'

const { confirmDelete, deletingTask } = useWorkspaceContext()
const dismiss = ref(null)
const busy = ref(false)
const previous = document.activeElement
onMounted(() => dismiss.value?.focus())
onBeforeUnmount(() => previous?.focus())

function cancel() {
  if (!busy.value) deletingTask.value = null
}
async function remove() {
  if (busy.value || offline.value) return
  busy.value = true
  try { await confirmDelete() } finally { busy.value = false }
}
</script>

<template>
  <div class="modal-layer" @mousedown.self="cancel" @keydown.esc.stop="cancel">
    <section class="modal confirm-modal" role="alertdialog" aria-modal="true" aria-label="删除任务">
      <header>
        <div>
          <h2>删除“{{ deletingTask.name }}”</h2>
        </div>
        <button class="modal-close" type="button" aria-label="关闭" :disabled="busy" @click="cancel">×</button>
      </header>
      <div class="modal-body confirm-copy">
        <p><strong>删除后无法恢复。</strong></p>
        <ul>
          <li>删除任务和全部运行记录</li>
          <li>删除脚本、模板、依赖和独立运行环境</li>
        </ul>
      </div>
      <footer>
        <button ref="dismiss" class="button ghost" type="button" :disabled="busy" @click="cancel">取消</button
        ><button class="button danger" type="button" @click="remove" :disabled="offline || busy">{{ busy ? '删除中…' : '确认删除' }}</button>
      </footer>
    </section>
  </div>
</template>

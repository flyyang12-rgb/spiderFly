<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { offline } from '../../lib/connection.js'
import { useWorkspaceContext } from '../../workspace/context'

const { forceStopExecution, stoppingBusy, stoppingExecution } = useWorkspaceContext()
const dialog = ref(null)
onMounted(() => dialog.value.showModal())
onBeforeUnmount(() => dialog.value?.close())
function cancel() {
  if (!stoppingBusy.value) stoppingExecution.value = null
}
</script>

<template>
  <Teleport to="body">
    <dialog ref="dialog" class="modal confirm-modal" role="alertdialog" aria-label="强制停止任务"
      @keydown.esc.stop @cancel.prevent="cancel" @click.self="cancel">
      <header>
        <h2>强制停止“{{ stoppingExecution.task_name }}”</h2>
        <button
          class="modal-close"
          type="button"
          aria-label="关闭"
          :disabled="stoppingBusy"
          @click="cancel"
        >
          ×
        </button>
      </header>
      <div class="modal-body confirm-copy">
        <p>将停止本次程序及子进程。未保存内容可能丢失，已完成的操作无法撤回。</p>
        <p>停止后保留日志，清理完成后继续下一项任务。</p>
      </div>
      <footer>
        <button class="button ghost" type="button" autofocus :disabled="stoppingBusy" @click="cancel">
          返回</button
        ><button class="button danger" type="button" :disabled="offline || stoppingBusy" @click="forceStopExecution">
          {{ stoppingBusy ? '正在提交…' : '确认强制停止' }}
        </button>
      </footer>
    </dialog>
  </Teleport>
</template>

<style scoped>
.confirm-modal { padding: 0; margin: auto; max-width: calc(100vw - 24px); color: var(--text); }
.confirm-modal:not([open]) { display: none; }
.confirm-modal::backdrop { background: rgba(23,38,29,.32); backdrop-filter: blur(3px); }
.confirm-modal h2 { overflow-wrap: anywhere; }
</style>

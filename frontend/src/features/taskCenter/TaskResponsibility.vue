<script setup>
import { computed, ref } from 'vue'
import { useWorkspaceContext } from '../../workspace/context'
import { useToday } from '../../workspace/useToday'
import { offline } from '../../lib/connection'
import { nextRunText, shortNextRun, taskOwnerName } from '../../lib/format'
import TaskOwnerSelect from '../tasks/TaskOwnerSelect.vue'

const props = defineProps({ task: { type: Object, required: true } })
const { isAdmin, toggleTask, transferTask } = useWorkspaceContext()
const today = useToday()
const next = computed(() => shortNextRun(props.task, today.now))
const owner = computed(() => taskOwnerName(props.task))
const exact = ref(false)
const busy = ref(false)

async function submit(ownerId) {
  if (busy.value || offline.value || !ownerId) return
  busy.value = true
  try {
    await transferTask(props.task.id, ownerId, props.task.owner_revision)
  } finally { busy.value = false }
}
</script>

<template>
  <div class="task-facts">
    <button class="plan-state" :class="{ enabled: task.enabled }" type="button" role="switch"
      :aria-checked="task.enabled" :aria-label="task.name + '启用状态'" :disabled="offline" @click="toggleTask(task)">
      <i></i>{{ task.enabled ? '已启用' : '已停用' }}
    </button>
    <span v-if="next" class="task-fact next-fact">下次执行
      <button v-if="task.next_run_at" type="button" class="next-run" :title="nextRunText(task)"
        :aria-expanded="exact" @click="exact = !exact">{{ exact ? nextRunText(task) : next }}</button>
      <span v-else class="next-run">{{ next }}</span>
    </span>
    <div class="task-fact owner-fact">负责人
      <div v-if="isAdmin" class="transfer">
        <TaskOwnerSelect :key="task.owner_revision" transfer :owner-name="owner" :exclude="task.owner_id"
          :disabled="offline" :busy="busy" @update:model-value="submit" />
      </div>
      <span v-else class="owner-name" :title="owner">{{ owner }}</span>
    </div>
  </div>
</template>

<style scoped>
.task-facts,.task-fact { display:flex; align-items:center; min-width:0; max-width:100% }
.task-facts { gap:4px 44px; font-size:var(--workspace-caption); color:var(--muted); min-height:32px }
.plan-state { flex:none; min-height:32px }
.task-fact { position:relative; gap:8px; white-space:nowrap }
.task-fact::before { content:''; position:absolute; left:-22px; width:1px; height:14px; background:var(--border) }
.owner-name { overflow:hidden; text-overflow:ellipsis; color:var(--ink); max-width:18em; font-weight:500 }
.transfer { min-width:0; margin-inline:-6px }
.transfer :deep(.ui-select-trigger) {
  gap:5px; height:32px; padding:0 8px; border:0; border-radius:7px;
  background:transparent; color:var(--ink); font:inherit; font-weight:500;
  transition:background-color 140ms ease, color 140ms ease;
}
.transfer :deep(.ui-select-trigger:hover:not(:disabled)),
.transfer :deep(.ui-select-trigger:focus-visible),
.transfer :deep(.ui-select-trigger[aria-expanded="true"]:not(:disabled)) {
  color:var(--brand-strong); background:var(--brand-soft); box-shadow:none;
}
.transfer :deep(.ui-select-trigger:active:not(:disabled)) { background:#d6eedf }
.transfer :deep(.ui-select-trigger:disabled) { background:transparent; color:var(--muted) }
.transfer :deep(.ui-select-menu) { border-radius:10px; box-shadow:0 4px 10px rgb(27 55 35 / 5%), 0 12px 28px rgb(27 55 35 / 9%) }
.next-fact { flex:none }
.next-run { color:var(--ink); font-variant-numeric:tabular-nums }
button.next-run { border:0; background:transparent; font:inherit; padding:4px 0; cursor:pointer }
button.next-run:hover { text-decoration:underline; text-underline-offset:3px }
@container (max-width:560px){
  .task-facts { display:grid; grid-template-columns:max-content minmax(0,1fr); column-gap:28px }
  .task-fact::before { left:-14px }
  .next-run { min-width:0; white-space:normal; overflow-wrap:anywhere; text-align:left }
  .next-fact + .owner-fact { grid-column:1 / -1 }
  .next-fact + .owner-fact::before { display:none }
}
</style>

<script setup>
import { computed, ref } from 'vue'
import { useWorkspaceContext } from '../../workspace/context'
import { offline } from '../../lib/connection'
import { taskOwnerName } from '../../lib/format'
import TaskOwnerSelect from '../tasks/TaskOwnerSelect.vue'
import PlanEgoNames from '../../components/PlanEgoNames.vue'

const props = defineProps({ task: { type: Object, required: true } })
const { isAdmin, transferTask } = useWorkspaceContext()
const egoProfiles = computed(() => Array.isArray(props.task.ego_profiles) ? props.task.ego_profiles : [])
const owner = computed(() => taskOwnerName(props.task))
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
    <div class="task-fact ego-fact">Ego 账号
      <PlanEgoNames v-if="egoProfiles.length" :profiles="egoProfiles" />
      <span v-else class="fact-empty">-</span>
    </div>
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
.task-facts {
  display:grid; align-items:center; gap:6px var(--plan-gap);
  grid-template-columns:var(--plan-columns);
  font-size:var(--workspace-caption); color:var(--muted); min-height:32px;
}
.task-fact { display:flex; align-items:center; min-width:0; max-width:100%; position:relative; gap:8px; white-space:nowrap }
.ego-fact { grid-column:1 / 3; gap:10px }
.owner-fact { grid-column:3 / -1 }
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
.fact-empty { color:var(--muted); font-weight:400 }
@container (width < 900px) {
  .task-facts { display:flex; flex-wrap:wrap; align-items:center; gap:6px 28px }
}
@container (max-width:560px) {
  .task-facts { flex-direction:column; align-items:flex-start; gap:6px }
}
</style>

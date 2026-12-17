<script setup>
import { ref, watch } from 'vue'
import { useWorkspaceContext } from '../../workspace/context'
import AiSettings from '../../AiSettings.vue'
import MembersPage from '../members/MembersPage.vue'
const emit = defineEmits(['session-expired'])
const { isSuperAdmin, me } = useWorkspaceContext()
const instanceGeneration = ref(0)
watch(me, (next, previous) => { if (next !== previous) instanceGeneration.value += 1 }, { flush: 'sync' })
</script>
<template>
  <section class="view-stack service-settings-page">
    <MembersPage />
    <AiSettings :key="instanceGeneration" :can-edit="isSuperAdmin" @session-expired="emit('session-expired')" />
  </section>
</template>
<style scoped>
.service-settings-page {
  grid-template-columns: repeat(2, minmax(0, 1fr));
  align-items: stretch;
  gap: 22px;
}
.service-settings-page :deep(.panel) {
  display: flex;
  flex-direction: column;
  height: 100%;
  border-radius: 16px;
  border: 1px solid #e4eae5;
  box-shadow: 0 1px 2px rgba(17, 46, 30, 0.03), 0 8px 22px -14px rgba(17, 46, 30, 0.09);
}
@media (max-width: 1120px) {
  .service-settings-page {
    grid-template-columns: minmax(0, 1fr);
    align-items: start;
    gap: 18px;
  }
  .service-settings-page :deep(.panel) {
    height: auto;
  }
}
</style>

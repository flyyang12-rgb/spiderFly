<script setup>
import { ref, watch } from 'vue'
import { useWorkspaceContext } from '../../workspace/context'
import AiSettings from '../../AiSettings.vue'
import MembersPage from '../members/MembersPage.vue'
import EgoProfilesPanel from './EgoProfilesPanel.vue'
const emit = defineEmits(['session-expired'])
const { isAdmin, isSuperAdmin, me } = useWorkspaceContext()
const instanceGeneration = ref(0)
const aiConfigOpen = ref(false)
watch(me, (next, previous) => {
  if (next !== previous) {
    instanceGeneration.value += 1
    aiConfigOpen.value = false
  }
}, { flush: 'sync' })
</script>
<template>
  <section class="view-stack service-settings-page">
    <MembersPage v-if="isAdmin" />
    <EgoProfilesPanel />
    <section v-if="isAdmin && !aiConfigOpen" class="panel ai-collapse-card" aria-label="AI 模型与密钥配置">
      <div class="ai-collapse-copy">
        <div class="ai-collapse-title">
          <h2>AI 模型与密钥配置</h2>
          <span class="optional-pill">选配</span>
        </div>
        <p>用于分析运行错误和生成维护建议。收起时不读取密钥。</p>
      </div>
      <button type="button" class="button secondary compact ai-collapse-toggle" :aria-expanded="false" @click="aiConfigOpen = true">
        展开配置
        <svg viewBox="0 0 16 16" aria-hidden="true"><path d="m4 6 4 4 4-4" /></svg>
      </button>
    </section>
    <AiSettings v-else-if="isAdmin" :key="instanceGeneration" :can-edit="isSuperAdmin" collapsible @collapse="aiConfigOpen = false" @session-expired="emit('session-expired')" />
  </section>
</template>
<style scoped>
.service-settings-page {
  grid-template-columns: minmax(0, 1fr);
  align-items: start;
  gap: 18px;
}
.service-settings-page :deep(.panel) {
  display: flex;
  flex-direction: column;
  border-radius: 16px;
  border: 1px solid #e4eae5;
  box-shadow: 0 1px 2px rgba(17, 46, 30, 0.03), 0 8px 22px -14px rgba(17, 46, 30, 0.09);
}
.ai-collapse-card {
  flex-direction: row !important;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 16px 22px;
  background: #fbfdfb;
}
.ai-collapse-copy {
  display: grid;
  gap: 3px;
  min-width: 0;
}
.ai-collapse-title {
  display: flex;
  align-items: center;
  gap: 8px;
}
.ai-collapse-title h2 {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
  color: #2f4539;
}
.optional-pill {
  padding: 1px 7px;
  border-radius: 999px;
  background: #eff4f1;
  border: 1px solid #dde6e0;
  color: #5b7164;
  font-size: 11.5px;
  font-weight: 500;
  line-height: 17px;
}
.ai-collapse-copy p {
  margin: 0;
  color: var(--muted);
  font-size: 13px;
}
.ai-collapse-toggle {
  flex: none;
  display: inline-flex;
  align-items: center;
  gap: 5px;
}
.ai-collapse-toggle svg {
  width: 14px;
  height: 14px;
  fill: none;
  stroke: currentColor;
  stroke-width: 1.8;
  stroke-linecap: round;
  stroke-linejoin: round;
}
@media (max-width: 600px) {
  .ai-collapse-card {
    flex-direction: column !important;
    align-items: flex-start;
    padding: 14px 16px;
  }
}
</style>

<script setup>
import { computed } from 'vue'

const props = defineProps({ names: { type: Array, required: true } })
const show = computed(() => props.names.some(name => typeof name === 'string' && [...name.trim()].length > 64))
</script>

<template>
  <small v-if="show" class="ego-name-hint" role="status">分身名超过 64 字符，仍可保存。使用知识库「70 登录底座」时建议缩短至 64 字符以内。</small>
</template>

<style scoped>
.ego-name-hint { color: var(--muted); font-size: 12px; font-weight: 400; line-height: 1.5; white-space: normal; }
</style>

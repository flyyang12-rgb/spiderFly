<script setup>
import { computed } from 'vue'
import { runStatusLabels } from './useHosts'

const props = defineProps({ blocks: { type: Array, required: true } })

const split = computed(() => {
  const startIndex = props.blocks.findIndex(block => block.kind === 'started')
  if (startIndex <= 0) return { prep: [], main: props.blocks, prepLines: 0 }
  const prep = props.blocks.slice(0, startIndex)
  if (prep.some(block => block.kind === 'stderr')) return { prep: [], main: props.blocks, prepLines: 0 }
  const prepLines = prep.reduce((sum, block) => sum + (block.text ? block.text.trim().split(/\r?\n/).length : 0), 0)
  return { prep, main: props.blocks.slice(startIndex), prepLines }
})

function blockText(block) {
  return block.text || ({
    started: '开始执行', finished: runStatusLabels[block.status] || '运行结束', uncertain: '状态待确认',
  }[block.kind] || '')
}
</script>

<template>
  <div v-if="blocks.length" class="run-log" tabindex="0" role="region" aria-label="日志内容">
    <details v-if="split.prep.length" class="prep-log">
      <summary>环境准备日志（已折叠 {{ split.prepLines }} 行，点击展开）</summary>
      <div class="prep-body">
        <pre v-for="block in split.prep" :key="block.seq">{{ blockText(block) }}</pre>
      </div>
    </details>
    <pre v-for="block in split.main" :key="block.seq" :class="{ 'log-error': block.kind === 'stderr', 'log-stage': block.kind === 'started' }" :aria-label="block.kind === 'stderr' ? '错误输出' : undefined">{{ blockText(block) }}</pre>
  </div>
  <p v-else class="log-empty">暂无日志</p>
</template>

<style scoped>
.run-log { max-height: max(280px, calc(100dvh - 300px)); overflow: auto; padding: 14px 16px; border: 1px solid var(--host-border); border-radius: 8px; background: var(--host-soft); overscroll-behavior: contain; }
.run-log pre { margin: 0; padding: 0; max-height: none; border: 0; border-radius: 0; background: transparent; color: var(--host-text); font: var(--log-font-size)/var(--log-line-height) Consolas, monospace; white-space: pre-wrap; overflow: visible; overflow-wrap: anywhere; }
.run-log .log-error { color: var(--host-log-error, #a53721); }
.run-log .log-stage { color: #8ea898; }
.prep-log { margin: 0 0 8px; padding-bottom: 8px; border-bottom: 1px dashed rgba(255, 255, 255, 0.12); }
.prep-log summary { cursor: pointer; list-style: none; display: inline-flex; align-items: center; gap: 6px; color: #8ea898; font: 12.5px/1.5 Consolas, monospace; user-select: none; }
.prep-log summary::-webkit-details-marker { display: none; }
.prep-log summary::before { content: '▸'; font-size: 11px; transition: transform 140ms ease; }
.prep-log[open] summary::before { transform: rotate(90deg); }
.prep-log summary:hover { color: #c7dfd0; }
.prep-body { margin-top: 8px; padding-left: 10px; border-left: 2px solid rgba(255, 255, 255, 0.12); opacity: 0.82; }
.run-log:focus-visible { outline: 2px solid var(--control-focus); outline-offset: 2px; }
.log-empty { color: var(--host-muted); font-size: var(--workspace-caption); }
</style>

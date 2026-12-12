<script setup>
defineProps({
  project: Boolean,
  filename: String,
  version: Number,
  action: String,
  disabled: Boolean,
  expanded: { type: Boolean, default: undefined },
})
defineEmits(['action'])
</script>

<template>
  <section class="program-panel" :aria-label="project ? '项目包' : '脚本与版本'">
    <div class="program-heading">
      <span class="program-icon" aria-hidden="true">
        <svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round" stroke-linecap="round">
          <path v-if="project" d="m12 2 9 5v10l-9 5-9-5V7zM3 7l9 5 9-5M12 12v10M7.5 4.5l9 5v3.2" />
          <path v-else d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8zm0 0v6h6M10 12l-2.5 2.5L10 17m4-5 2.5 2.5L14 17" />
        </svg>
      </span>
      <div class="program-info">
        <div class="program-title">
          <strong>{{ project ? 'ZIP 项目包' : 'Python 脚本' }}</strong>
          <span v-if="version != null" aria-live="polite"><span class="sr-only">当前版本 </span><span class="version">v{{ version }}</span></span>
          <slot v-else name="state" />
        </div>
        <div v-if="filename" class="program-file"><span v-if="project">入口</span><code>{{ filename }}</code></div>
      </div>
      <button v-if="action" type="button" class="button secondary program-action" :disabled="disabled"
        :aria-expanded="expanded" @click="$emit('action')">
        <svg v-if="!expanded" viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round" aria-hidden="true">
          <path d="M12 15V3m-5 5 5-5 5 5M4 15v4a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-4" />
        </svg>
        {{ action }}
      </button>
    </div>
    <slot />
  </section>
</template>

<style scoped>
.program-panel {
  min-width: 0;
  container-type: inline-size;
  border: 1px solid #dce6df;
  border-radius: 12px;
  color: var(--text);
  background: var(--surface);
  font-size: var(--workspace-caption);
  line-height: 1.55;
  overflow-wrap: anywhere;
}
.program-heading {
  display: grid;
  grid-template-columns: auto minmax(0, 1fr) auto;
  align-items: center;
  gap: 12px;
  padding: 22px 16px;
  background: #f7faf8;
  border-radius: 11px 11px 0 0;
}
.program-heading:last-child { border-radius: 11px; }
.program-icon { display: grid; place-items: center; width: 42px; height: 42px; color: var(--brand-strong); background: #e4f3e9; border-radius: 10px; }
.program-info { min-width: 0; display: grid; gap: 4px; }
.program-title { display: flex; flex-wrap: wrap; gap: 4px 8px; align-items: center; }
.program-title strong { color: var(--ink); font-weight: 600; font-size: var(--workspace-body); }
.version { display: inline-block; font: 600 12px/20px "Segoe UI", sans-serif; padding: 0 7px; border-radius: 6px; background: #e1f2e7; color: var(--brand-strong); }
.program-file { display: flex; align-items: baseline; gap: 6px; min-width: 0; color: var(--muted); }
.program-file span { flex: none; font-size: 12px; }
.program-file code { font: 13px/18px Consolas, monospace; overflow-wrap: anywhere; }
.program-heading .program-action { min-width: 112px; min-height: 34px; padding: 0 11px; font-size: 13px; gap: 6px; border-color: #cedbd1; color: var(--brand-strong); }
.program-action:hover:not(:disabled), .program-action[aria-expanded=true] { background: var(--brand-soft); border-color: #a2c8af; }
.program-panel :deep(:is(button, summary, a):focus-visible) { outline: 2px solid var(--brand); outline-offset: 1px; }
.program-panel :deep(.fold-trigger:focus-visible) { outline-offset: -3px; border-radius: 8px; }
.program-panel :deep(.version-message) { margin: 0; padding: 10px 16px; border-top: 1px solid var(--border-soft); color: var(--brand-strong); }
.program-panel :deep([role=alert]) { color: #a53b29; }
@container (max-width: 382px) {
  .program-heading { grid-template-columns: auto minmax(0, 1fr); gap: 12px; padding: 12px; }
  .program-action { grid-column: 1 / -1; min-height: 36px; }
}
</style>

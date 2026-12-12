<script setup>
import { useId } from 'vue'

const open = defineModel({ type: Boolean, default: false })
defineProps({ label: { type: String, required: true }, count: Number, disabled: Boolean })
const id = useId()
</script>

<template>
  <div class="version-fold">
    <button type="button" class="fold-trigger" :disabled="disabled" :aria-expanded="open" :aria-controls="id" @click="open = !open">
      <svg viewBox="0 0 24 24" width="17" height="17" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round" stroke-linecap="round" aria-hidden="true">
        <slot name="icon"><path d="M3 4v5h5M3.6 9a9 9 0 1 1-.1 6M12 7v5l3.5 2" /></slot>
      </svg>
      <span>{{ label }}</span>
      <span v-if="count != null" class="fold-count" aria-hidden="true">{{ count }}</span>
      <svg class="chevron" viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round" stroke-linecap="round" aria-hidden="true">
        <path d="m6 3.5 4.5 4.5L6 12.5" />
      </svg>
    </button>
    <div :id="id" v-show="open" class="fold-body"><slot v-if="open" /></div>
  </div>
</template>

<style scoped>
.version-fold { border-top: 1px solid var(--border-soft); min-width: 0; }
.fold-trigger {
  display: flex; width: 100%; min-height: 52px; align-items: center; gap: 8px; text-align: left;
  color: var(--ink); background: transparent; border: 0; padding: 8px 16px;
  font-size: 14px; cursor: pointer; transition: background 140ms ease;
}
.version-fold:last-child .fold-trigger[aria-expanded=false] { border-radius: 0 0 11px 11px; }
.fold-trigger:hover:not(:disabled) { background: var(--surface-subtle); }
.fold-trigger:disabled { opacity: .55; cursor: not-allowed; }
.fold-trigger svg { color: var(--muted); flex: none; }
.fold-count { background: #f0f3f1; color: var(--muted); border-radius: 6px; min-width: 21px; padding: 0 6px; font-size: 12px; text-align: center; line-height: 20px; }
.chevron { margin-left: auto; transition: transform 140ms ease; }
.fold-trigger[aria-expanded=true], .fold-trigger[aria-expanded=true] svg { color: var(--brand-strong); }
.fold-trigger[aria-expanded=true] .chevron { transform: rotate(90deg); }
.fold-body { padding: 0 16px 12px; }
@container (max-width: 382px) {
  .fold-trigger { padding-inline: 12px; min-height: 46px; }
  .fold-body { padding-inline: 12px; }
}
@media (prefers-reduced-motion: reduce) { .chevron, .fold-trigger { transition: none; } }
</style>

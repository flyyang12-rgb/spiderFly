<script setup>
import { ref, useId, watch } from 'vue'

defineProps({ label: { type: String, required: true }, below: Boolean })
const id = useId()
const visible = ref(false)
const trigger = ref(null)

watch(visible, (open, _, cleanup) => {
  if (!open) return
  function dismiss(event) {
    if (event.type === 'keydown') {
      if (event.key !== 'Escape') return
      event.stopPropagation()
    } else if (trigger.value?.contains(event.target)) return
    visible.value = false
  }
  document.addEventListener('keydown', dismiss, true)
  document.addEventListener('pointerdown', dismiss, true)
  cleanup(() => {
    document.removeEventListener('keydown', dismiss, true)
    document.removeEventListener('pointerdown', dismiss, true)
  })
})
</script>

<template>
  <div class="field-help">
    <slot />
    <span ref="trigger" class="help-trigger" @pointerenter="$event.pointerType === 'mouse' && (visible = true)"
      @pointerleave="$event.pointerType === 'mouse' && (visible = false)">
      <button type="button" :aria-label="label" :aria-describedby="visible ? id : undefined"
        @focus="$event.target.matches(':focus-visible') && (visible = true)"
        @click="visible = $event.pointerType === 'touch' ? !visible : true" @blur="visible = false">
        <svg width="16" height="16" viewBox="0 0 20 20" fill="none" stroke="currentColor" aria-hidden="true">
          <circle cx="10" cy="10" r="8"/><path d="M10 9v5M10 6v.5" stroke-width="1.6" stroke-linecap="round"/>
        </svg>
      </button>
      <span v-if="visible" :id="id" role="tooltip" :class="{ below }"><slot name="hint" /></span>
    </span>
  </div>
</template>

<style scoped>
.field-help { position: relative; display: flex; align-items: center; gap: 3px; min-width: 0; }
.help-trigger, button { display: inline-flex; }
button { width: 24px; height: 24px; align-items: center; justify-content: center; border: 0; background: transparent; color: var(--muted); padding: 0; cursor: help; }
button:is(:hover,:focus-visible) { color: var(--brand-strong); }
[role="tooltip"] { position: absolute; z-index: 5; bottom: 100%; left: 0; width: min(100%, 300px); padding: 9px 12px; border-radius: 7px; background: #242d27; color: white; font-size: 13px; font-weight: 400; line-height: 1.6; box-shadow: 0 4px 14px #152c1b24; }
[role="tooltip"].below { bottom: auto; top: 100%; }
</style>

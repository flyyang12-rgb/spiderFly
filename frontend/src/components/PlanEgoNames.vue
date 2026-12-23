<script setup>
import { nextTick, onBeforeUnmount, ref, watch } from 'vue'
import EgoAvatar from './EgoAvatar.vue'

const props = defineProps({
  profiles: { type: Array, required: true },
})

const trigger = ref(null)
const popover = ref(null)
const open = ref(false)
const menuStyle = ref({})

watch(() => props.profiles, () => close())

function place() {
  if (!open.value || !trigger.value) return
  const rect = trigger.value.getBoundingClientRect()
  if (rect.bottom <= 0 || rect.top >= window.innerHeight) {
    close()
    return
  }
  const below = window.innerHeight - rect.bottom - 14
  const above = rect.top - 14
  const estHeight = Math.min(240, props.profiles.length * 36 + 14)
  const upwards = below < estHeight && above > below
  const width = Math.min(Math.max(rect.width + 20, 188), window.innerWidth - 16)
  menuStyle.value = {
    left: Math.max(8, Math.min(rect.left, window.innerWidth - width - 8)) + 'px',
    minWidth: width + 'px',
    top: upwards ? 'auto' : rect.bottom + 6 + 'px',
    bottom: upwards ? window.innerHeight - rect.top + 6 + 'px' : 'auto',
    maxHeight: Math.max(80, Math.min(260, upwards ? above : below)) + 'px',
  }
}

function outside(event) {
  if (trigger.value?.contains(event.target) || popover.value?.contains(event.target)) return
  close()
}

function onKeydown(event) {
  if (event.key === 'Escape') {
    event.preventDefault()
    event.stopPropagation()
    close(true)
  }
}

function close(restore = false) {
  if (!open.value) return
  open.value = false
  document.removeEventListener('pointerdown', outside, true)
  document.removeEventListener('keydown', onKeydown, true)
  window.removeEventListener('resize', place)
  window.removeEventListener('scroll', place, true)
  if (popover.value?.matches(':popover-open')) popover.value.hidePopover()
  if (restore) trigger.value?.focus({ preventScroll: true })
}

async function toggle() {
  if (open.value) {
    close()
    return
  }
  open.value = true
  await nextTick()
  if (!open.value || !popover.value) return
  place()
  if (!open.value) return
  popover.value.showPopover()
  document.addEventListener('pointerdown', outside, true)
  document.addEventListener('keydown', onKeydown, true)
  window.addEventListener('resize', place)
  window.addEventListener('scroll', place, true)
}

onBeforeUnmount(() => close())
</script>

<template>
  <span v-if="profiles.length === 1" class="ego-single" :title="profiles[0]">
    <EgoAvatar :name="profiles[0]" :size="16" />
    <span>{{ profiles[0] }}</span>
  </span>
  <span v-else-if="profiles.length > 1" class="ego-multi">
    <button
      ref="trigger"
      type="button"
      class="ego-trigger"
      :aria-expanded="open"
      aria-haspopup="dialog"
      :title="profiles.join('、')"
      @click="toggle"
    >
      <EgoAvatar :name="profiles[0]" :size="16" />
      <span class="ego-primary">{{ profiles[0] }}</span>
      <span class="ego-more">等 {{ profiles.length }} 个</span>
      <svg class="ego-caret" width="14" height="14" viewBox="0 0 16 16" fill="none" stroke="currentColor"
        stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
        <path d="m4 6 4 4 4-4" />
      </svg>
    </button>
    <div
      ref="popover"
      popover="manual"
      class="ego-popover"
      role="dialog"
      aria-label="已绑定的 Ego 账号"
      :style="menuStyle"
    >
      <ul class="ego-popover-list">
        <li v-for="name in profiles" :key="name">
          <EgoAvatar :name="name" :size="16" />
          <span>{{ name }}</span>
        </li>
      </ul>
    </div>
  </span>
</template>

<style scoped>
.ego-single {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  color: var(--ink);
  font-weight: 500;
  max-width: 18em;
  min-width: 0;
}
.ego-single > span:last-child {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.ego-multi {
  display: inline-flex;
  align-items: center;
  min-width: 0;
  margin-inline: -6px;
}
.ego-trigger {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 32px;
  padding: 0 7px;
  border: 0;
  border-radius: 7px;
  background: transparent;
  color: var(--ink);
  font: inherit;
  font-weight: 500;
  cursor: pointer;
  max-width: 100%;
  transition: background-color 140ms ease, color 140ms ease;
}
.ego-trigger:hover,
.ego-trigger:focus-visible,
.ego-trigger[aria-expanded="true"] {
  color: var(--brand-strong);
  background: var(--brand-soft);
}
.ego-primary {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 14em;
}
.ego-more {
  color: var(--muted);
  font-weight: 400;
  flex: none;
  margin-left: 1px;
  font-variant-numeric: tabular-nums;
}
.ego-trigger:is(:hover, :focus-visible, [aria-expanded="true"]) .ego-more {
  color: var(--brand-strong);
}
.ego-caret {
  flex: none;
  opacity: 0.7;
  transition: transform 140ms ease;
}
.ego-trigger[aria-expanded="true"] .ego-caret {
  transform: rotate(180deg);
}
.ego-popover {
  position: fixed;
  margin: 0;
  padding: 6px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: var(--surface);
  color: var(--ink);
  box-shadow: 0 4px 10px rgb(27 55 35 / 5%), 0 12px 28px rgb(27 55 35 / 9%);
  overflow-y: auto;
}
.ego-popover-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  gap: 2px;
}
.ego-popover-list li {
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 6px 10px;
  border-radius: 7px;
  font-size: 13px;
  font-weight: 500;
  color: var(--ink);
  white-space: nowrap;
}
.ego-popover-list li:hover {
  background: #f4f8f5;
}
</style>

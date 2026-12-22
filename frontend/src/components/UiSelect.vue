<script setup>
import { computed, nextTick, onBeforeUnmount, ref, useId, watch } from 'vue'

defineOptions({ inheritAttrs: false })
const props = defineProps({
  modelValue: { default: '' },
  options: { type: Array, default: () => [] },
  label: String,
  searchPlaceholder: String,
  confirmText: String,
  placeholder: { type: String, default: '请选择' },
  disabled: Boolean,
  required: Boolean,
})
const emit = defineEmits(['update:modelValue'])
const root = ref(null)
const trigger = ref(null)
const menu = ref(null)
const open = ref(false)
const current = ref(-1)
const menuStyle = ref({})
const id = useId()
const selected = computed(() => props.options.find(option => String(option.value) === String(props.modelValue)))
const query = ref('')
const filter = ref(null)
const listbox = ref(null)
const pending = ref(null)
const chosen = computed(() => props.confirmText ? pending.value : props.modelValue)
const choices = computed(() => {
  const text = query.value.trim().toLowerCase()
  return text ? props.options.filter(item => (item.label + ' ' + item.value).toLowerCase().includes(text)) : props.options
})
const canConfirm = computed(() => pending.value !== null && choices.value.some(option =>
  !option.disabled && String(option.value) === String(pending.value)))
const enabled = computed(() => choices.value.map((option, index) => option.disabled ? -1 : index).filter(index => index >= 0))
let search = ''
let searchTimer

function unavailable() {
  return props.disabled || trigger.value?.matches(':disabled')
}

function place() {
  if (!open.value || !trigger.value) return
  const rect = trigger.value.getBoundingClientRect()
  if (rect.bottom <= 0 || rect.top >= innerHeight) {
    close()
    return
  }
  const below = innerHeight - rect.bottom - 14
  const above = rect.top - 14
  const maxHeight = props.confirmText ? 324 : 240
  const height = props.options.length * 40 + 12 + (props.confirmText ? 54 : 0) + (props.searchPlaceholder ? 48 : 0)
  const upwards = below < Math.min(maxHeight, height) && above > below
  const width = Math.min(Math.max(rect.width, props.confirmText ? 224 : 160), innerWidth - 16)
  menuStyle.value = {
    left: Math.max(8, Math.min(rect.left, innerWidth - width - 8)) + 'px',
    width: width + 'px',
    top: upwards ? 'auto' : rect.bottom + 6 + 'px',
    bottom: upwards ? innerHeight - rect.top + 6 + 'px' : 'auto',
    maxHeight: Math.max(20, Math.min(maxHeight, upwards ? above : below)) + 'px',
  }
}

function outside(event) {
  if (!root.value?.contains(event.target)) close()
}

function close(restore = false) {
  if (!open.value) return
  open.value = false
  pending.value = null
  query.value = ''
  document.removeEventListener('pointerdown', outside, true)
  window.removeEventListener('resize', place)
  window.removeEventListener('scroll', place, true)
  if (menu.value?.matches(':popover-open')) menu.value.hidePopover()
  if (restore) trigger.value?.focus({ preventScroll: true })
}

function scroll() {
  menu.value?.querySelector('[data-active="true"]')?.scrollIntoView({ block: 'nearest' })
}

async function show(index) {
  if (unavailable() || open.value) return
  open.value = true
  const initial = typeof index === 'number' ? index : props.options.indexOf(selected.value)
  current.value = enabled.value.includes(initial) ? initial : enabled.value[0] ?? -1
  await nextTick()
  if (!open.value || !menu.value) return
  place()
  if (!open.value) return
  menu.value.showPopover()
  ;(filter.value || listbox.value).focus({ preventScroll: true })
  scroll()
  document.addEventListener('pointerdown', outside, true)
  window.addEventListener('resize', place)
  window.addEventListener('scroll', place, true)
}

function choose(index) {
  const option = choices.value[index]
  if (unavailable() || !option || option.disabled) return
  if (props.confirmText) {
    pending.value = option.value
    return
  }
  emit('update:modelValue', option.value)
  close(true)
}

function confirm() {
  if (!canConfirm.value || unavailable()) return
  emit('update:modelValue', pending.value)
  close(true)
}

function keydown(event) {
  if (unavailable() || event.isComposing) return
  if (event.target === filter.value && !['Tab', 'Enter', 'Escape', 'ArrowUp', 'ArrowDown'].includes(event.key)) return
  if (event.key === 'Tab') {
    if (props.confirmText) return
    close(true)
    return
  }
  if (event.key === 'Escape') {
    if (open.value) {
      event.preventDefault()
      event.stopPropagation()
      close(true)
    }
    return
  }
  if (props.confirmText && event.target.closest('button') && event.target !== trigger.value) return
  if (['Enter', ' '].includes(event.key)) {
    event.preventDefault()
    if (open.value) choose(current.value)
    else show()
    return
  }
  if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
    event.preventDefault()
    if (!open.value) {
      show()
      return
    }
    const list = enabled.value
    if (!list.length) return
    const index = list.indexOf(current.value)
    if (event.key === 'Home') current.value = list[0]
    else if (event.key === 'End') current.value = list.at(-1)
    else current.value = list[(index + (event.key === 'ArrowDown' ? 1 : -1) + list.length) % list.length]
    nextTick(scroll)
    return
  }
  if (event.key.length === 1 && !event.ctrlKey && !event.metaKey && !event.altKey) {
    event.preventDefault()
    search += event.key.toLowerCase()
    clearTimeout(searchTimer)
    searchTimer = setTimeout(() => { search = '' }, 600)
    const index = props.options.findIndex(option => !option.disabled && String(option.label).toLowerCase().startsWith(search))
    if (index < 0) return
    if (!open.value) show(index)
    else { current.value = index; nextTick(scroll) }
  }
}

watch(query, () => { pending.value = null })
watch(() => props.disabled, value => { if (value) close() })
watch(() => props.modelValue, () => {
  if (open.value) {
    current.value = choices.value.indexOf(selected.value)
    if (!enabled.value.includes(current.value)) current.value = enabled.value[0] ?? -1
    nextTick(scroll)
  }
})
watch(choices, (options, previous) => {
  if (!open.value) return
  // Refreshing status text must not scroll a long list back to its active row.
  if (options !== previous && options.length === previous?.length && options.every((option, index) => {
    const before = previous[index]
    return option.value === before.value && option.label === before.label && option.disabled === before.disabled
  })) return
  const value = previous?.[current.value]?.value
  current.value = options.findIndex(option => !option.disabled && String(option.value) === String(value))
  if (current.value < 0) current.value = enabled.value[0] ?? -1
  nextTick(() => { place(); scroll() })
}, { deep: true })
onBeforeUnmount(() => {
  close()
  clearTimeout(searchTimer)
})
</script>

<template>
  <div ref="root" class="ui-select" @keydown="keydown"
    @focusout="event => { if (!root.contains(event.relatedTarget)) close() }">
    <select class="ui-select-native" tabindex="-1" aria-hidden="true" :value="modelValue"
      :required="required" :disabled="disabled" @invalid.prevent="show()"
      @change="choose(options.findIndex(option => String(option.value) === $event.target.value))">
      <option v-if="!selected" value="">{{ placeholder }}</option>
      <option v-for="option in options" :key="String(option.value)" :value="option.value" :disabled="option.disabled">{{ option.label }}</option>
    </select>
    <button ref="trigger" v-bind="$attrs" class="ui-select-trigger" type="button"
      :role="confirmText ? undefined : 'combobox'" :aria-haspopup="confirmText ? 'dialog' : 'listbox'"
      :aria-label="label" :aria-expanded="open" :aria-controls="id"
      :aria-required="confirmText ? undefined : required" :disabled="disabled" @click="open ? close() : show()">
      <slot name="trigger">
        <slot v-if="selected" name="option" :option="selected"><span>{{ selected.label || placeholder }}</span></slot>
        <span v-else class="placeholder">{{ placeholder }}</span>
        <i aria-hidden="true"></i>
      </slot>
    </button>
    <div v-if="open" ref="menu" class="ui-select-menu" :class="{ 'confirm-menu': confirmText }"
      popover="manual" :style="menuStyle" :id="confirmText ? id : undefined"
      :role="confirmText ? 'dialog' : undefined" :aria-label="confirmText ? label : undefined">
      <div v-if="searchPlaceholder" class="ui-select-search">
        <input ref="filter" v-model="query" type="search" autocomplete="off" :placeholder="searchPlaceholder" :aria-label="searchPlaceholder">
      </div>
      <div ref="listbox" :id="confirmText ? undefined : id" class="ui-select-list" role="listbox" :aria-label="label"
        :aria-activedescendant="current >= 0 ? id + '-' + current : undefined" tabindex="-1">
        <div v-for="(option, index) in choices" :id="id + '-' + index" :key="String(option.value)"
          class="ui-select-option" role="option" :aria-selected="String(option.value) === String(chosen)"
          :aria-disabled="Boolean(option.disabled)" :data-active="index === current"
          @pointermove="!option.disabled && (current = index)" @pointerdown.prevent
          @click.stop="choose(index)">
          <slot name="option" :option="option"><span>{{ option.label }}</span></slot>
          <b v-if="String(option.value) === String(chosen)" aria-hidden="true">✓</b>
        </div>
        <p v-if="!choices.length"><slot name="empty">暂无选项</slot></p>
      </div>
      <div v-if="confirmText" class="select-actions">
        <button class="text-button" type="button" @click="close(true)">取消</button>
        <button class="button primary compact" type="button" :disabled="!canConfirm" @click="confirm">{{ confirmText }}</button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.ui-select { position: relative; min-width: 0; width: 100%; }
.ui-select-native { display: none; }
.ui-select-trigger { display: flex; align-items: center; justify-content: space-between; gap: 14px; width: 100%; height: var(--field-height, 42px); padding: 0 12px; border: 1px solid var(--border); border-radius: 8px; background: var(--surface); color: var(--text); font: inherit; font-size: var(--workspace-body, 15px); text-align: left; cursor: pointer; }
.ui-select-trigger > span { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ui-select-trigger .placeholder { color: var(--muted); }
.ui-select-trigger i { width: 7px; height: 7px; flex: none; border-right: 1.5px solid var(--muted); border-bottom: 1.5px solid var(--muted); transform: translateY(-2px) rotate(45deg); }
.ui-select-trigger:hover:not(:disabled) { border-color: #b6c7bb; }
.ui-select-trigger[aria-expanded="true"]:not(:disabled) { border-color: var(--brand); box-shadow: 0 0 0 2px #00913912; }
.ui-select-trigger[aria-expanded="true"] i { transform: translateY(2px) rotate(225deg); }
.ui-select-trigger:disabled { background: var(--surface-subtle); color: var(--muted); cursor: not-allowed; }
.ui-select-menu { position: fixed; inset: auto; margin: 0; box-sizing: border-box; overflow: auto; overscroll-behavior: contain; padding: 5px; border: 1px solid var(--border); border-radius: 9px; background: var(--surface); color: var(--text); box-shadow: 0 8px 24px #1b372317; outline: none; font-family: inherit; }
.ui-select-search { position:sticky; top:-5px; background:var(--surface); padding:4px 4px 8px; }
.ui-select-search input { width:100%; height:36px; padding:0 10px; border:1px solid var(--border); border-radius:7px; font:inherit; }
.ui-select-list { outline:none }
.ui-select-menu:not(.confirm-menu) .ui-select-search ~ .ui-select-list .ui-select-option { scroll-margin-top:48px }
.confirm-menu:popover-open { display:flex; flex-direction:column; overflow:hidden; animation:select-in 120ms ease-out }
.confirm-menu .ui-select-list { overflow:auto; overscroll-behavior:contain; min-height:0 }
.confirm-menu .ui-select-option { white-space:normal; min-height:36px; font-size:14px; padding:7px 10px }
.select-actions { display:flex; gap:8px; justify-content:flex-end; align-items:center; flex:none; margin-top:4px; padding:8px 4px 4px; border-top:1px solid var(--border-soft) }
.select-actions .button,.select-actions .text-button { min-height:32px; height:32px; padding:0 12px; font-size:13px }
.select-actions .text-button { color:var(--muted); border-color:transparent }
@keyframes select-in { from { opacity:0; transform:translateY(2px) } }
@media (prefers-reduced-motion:reduce) { .confirm-menu:popover-open { animation:none } }
.ui-select-menu::backdrop { background: transparent; pointer-events: none; }
.ui-select-option { display: flex; justify-content: space-between; gap: 12px; min-height: 38px; padding: 8px 10px; border-radius: 6px; font-size: var(--workspace-body, 15px); line-height: 1.5; cursor: pointer; }
.ui-select-option > span { min-width: 0; overflow-wrap: anywhere; }
.ui-select-option[data-active="true"] { background: var(--surface-subtle); }
.ui-select-option[aria-selected="true"] { color: var(--brand-strong); background: var(--brand-soft); }
.ui-select-option[aria-disabled="true"] { color: var(--faint); cursor: not-allowed; }
.ui-select-option b { font-weight: 500; }
.ui-select-menu p { padding: 8px 10px; margin: 0; color: var(--muted); font-size: 13px; }
</style>

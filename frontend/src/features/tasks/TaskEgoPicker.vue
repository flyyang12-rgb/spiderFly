<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { useWorkspaceContext } from '../../workspace/context'
import EgoAvatar from '../../components/EgoAvatar.vue'
import EgoNameHint from '../../components/EgoNameHint.vue'

const props = defineProps({
  modelValue: { type: Array, default: () => [] },
  disabled: Boolean,
})
const emit = defineEmits(['update:modelValue'])

const { egoProfiles, egoProfilesLoaded, egoProfilesLoading, loadEgoProfiles } = useWorkspaceContext()
const open = ref(false)
const query = ref('')
const root = ref(null)
const input = ref(null)

const selected = computed(() => Array.isArray(props.modelValue) ? props.modelValue : [])
const selectedKeys = computed(() => new Set(selected.value.map(item => item.toLowerCase())))

const filtered = computed(() => {
  const q = query.value.trim().toLowerCase()
  if (!q) return egoProfiles.value
  return egoProfiles.value.filter(item =>
    item.name.toLowerCase().includes(q) || (item.shop_name || '').toLowerCase().includes(q),
  )
})

const customCandidate = computed(() => {
  const text = query.value.trim()
  if (!text || text.length > 80) return ''
  const key = text.toLowerCase()
  if (selectedKeys.value.has(key)) return ''
  if (egoProfiles.value.some(item => item.name.toLowerCase() === key)) return ''
  return text
})

function toggleName(name) {
  if (props.disabled) return
  const cleaned = String(name || '').trim()
  if (!cleaned) return
  const key = cleaned.toLowerCase()
  if (selectedKeys.value.has(key)) {
    emit('update:modelValue', selected.value.filter(item => item.toLowerCase() !== key))
  } else {
    emit('update:modelValue', [...selected.value, cleaned])
  }
}

function removeName(name) {
  if (props.disabled) return
  const key = name.toLowerCase()
  emit('update:modelValue', selected.value.filter(item => item.toLowerCase() !== key))
}

function addFromInput() {
  const text = query.value.trim()
  if (!text) return
  const exact = egoProfiles.value.find(item => item.name.toLowerCase() === text.toLowerCase())
  const target = exact ? exact.name : text
  if (!selectedKeys.value.has(target.toLowerCase())) {
    emit('update:modelValue', [...selected.value, target])
  }
  query.value = ''
}

async function toggleMenu() {
  if (props.disabled) return
  open.value = !open.value
  if (open.value) {
    if (!egoProfilesLoaded.value) void loadEgoProfiles({ quiet: true })
    await nextTick()
    input.value?.focus({ preventScroll: true })
  } else {
    query.value = ''
  }
}

function closeMenu() {
  open.value = false
  query.value = ''
}

function onPointerDown(event) {
  if (open.value && root.value && !root.value.contains(event.target)) closeMenu()
}

onMounted(() => {
  document.addEventListener('pointerdown', onPointerDown)
  if (!egoProfilesLoaded.value) void loadEgoProfiles({ quiet: true })
})
onBeforeUnmount(() => {
  document.removeEventListener('pointerdown', onPointerDown)
})
</script>

<template>
  <div ref="root" class="field ego-picker">
    <div class="ego-picker-head">
      <span>Ego 账号</span>
      <small>选填</small>
    </div>
    <div class="ego-picker-box" :class="{ disabled }">
      <span v-for="name in selected" :key="name" class="ego-selected-tag">
        <EgoAvatar :name="name" :size="16" />
        <span>{{ name }}</span>
        <button type="button" :disabled="disabled" :aria-label="'移除 ' + name" @click="removeName(name)">×</button>
      </span>
      <button
        type="button"
        class="ego-add-trigger"
        :disabled="disabled"
        :aria-expanded="open"
        aria-haspopup="listbox"
        @click="toggleMenu"
      >
        {{ selected.length ? '+ 添加' : '选择账号' }}
      </button>
    </div>
    <EgoNameHint :names="[...selected, query]" />
    <div v-if="open" class="ego-picker-menu" role="listbox" aria-label="Ego 账号列表" @keydown.esc.stop.prevent="closeMenu">
      <input
        ref="input"
        v-model="query"
        type="text"
        class="ego-picker-search"
        maxlength="80"
        placeholder="搜索或输入 Ego 名称后回车"
        @keydown.enter.prevent="addFromInput"
      />
      <div class="ego-picker-options">
        <p v-if="egoProfilesLoading && !egoProfiles.length" class="ego-picker-empty">正在读取账号…</p>
        <button
          v-for="item in filtered"
          :key="item.id"
          type="button"
          role="option"
          class="ego-picker-option"
          :aria-selected="selectedKeys.has(item.name.toLowerCase())"
          @click="toggleName(item.name)"
        >
          <EgoAvatar :name="item.name" :size="20" />
          <span class="ego-opt-copy">
            <strong>{{ item.name }}</strong>
            <small v-if="item.shop_name">{{ item.shop_name }}</small>
          </span>
          <span class="ego-opt-check" aria-hidden="true">{{ selectedKeys.has(item.name.toLowerCase()) ? '✓' : '' }}</span>
        </button>
        <button
          v-if="customCandidate"
          type="button"
          class="ego-picker-option custom"
          @click="addFromInput"
        >
          <span class="ego-opt-copy"><strong>添加「{{ customCandidate }}」</strong></span>
        </button>
        <p v-if="!egoProfilesLoading && !filtered.length && !customCandidate" class="ego-picker-empty">
          {{ egoProfiles.length ? '无匹配账号' : '暂无已保存账号，可直接输入名称回车' }}
        </p>
      </div>
    </div>
  </div>
</template>

<style scoped>
.ego-picker { position: relative; gap: 6px; }
.ego-picker-head { display: flex; align-items: center; justify-content: space-between; gap: 6px; }
.ego-picker-head small { color: var(--muted); font-weight: 400; font-size: var(--workspace-caption); }
.ego-picker-box {
  display: flex; flex-wrap: wrap; align-items: center; gap: 6px;
  min-height: 38px; padding: 5px 8px; border: 1px solid var(--border);
  border-radius: 8px; background: var(--surface);
}
.ego-picker-box.disabled { opacity: 0.6; background: var(--surface-subtle); }
.ego-selected-tag {
  display: inline-flex; align-items: center; gap: 5px; max-width: 100%;
  padding: 2px 6px 2px 8px; border-radius: 999px;
  background: #f0f5f2; border: 1px solid #d7e5dc; color: #1f3b2c;
  font-size: 12.5px; line-height: 18px;
}
.ego-selected-tag > span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ego-selected-tag button {
  border: 0; background: none; padding: 0 2px; color: var(--muted);
  font-size: 14px; line-height: 1; cursor: pointer;
}
.ego-selected-tag button:hover:not(:disabled) { color: #b73d2a; }
.ego-add-trigger {
  border: 0; background: transparent; padding: 3px 6px; border-radius: 6px;
  color: var(--muted); font: inherit; font-size: 13px; cursor: pointer;
}
.ego-add-trigger:hover:not(:disabled) { background: #eff5f1; color: var(--brand-strong); }
.ego-add-trigger:disabled { cursor: not-allowed; }
.ego-picker-menu {
  position: absolute; left: 0; right: 0; top: calc(100% + 4px); z-index: 30;
  background: var(--surface); border: 1px solid var(--border); border-radius: 10px;
  box-shadow: 0 4px 12px rgba(27, 55, 35, 0.08), 0 12px 28px rgba(27, 55, 35, 0.1);
  padding: 8px; display: grid; gap: 6px;
}
.ego-picker-search {
  width: 100%; height: 34px; padding: 0 10px; border: 1px solid var(--border);
  border-radius: 7px; font-size: 13px; color: var(--ink); background: #fbfdfb;
}
.ego-picker-options { max-height: 200px; overflow-y: auto; display: grid; gap: 2px; }
.ego-picker-option {
  display: flex; align-items: center; gap: 8px; width: 100%; text-align: left;
  padding: 7px 8px; border: 0; border-radius: 7px; background: transparent;
  color: var(--ink); font: inherit; font-size: 13px; cursor: pointer;
}
.ego-picker-option:hover { background: #f2f7f4; }
.ego-picker-option[aria-selected="true"] { background: var(--brand-soft); color: var(--brand-strong); }
.ego-opt-copy { display: grid; min-width: 0; flex: 1; gap: 1px; }
.ego-opt-copy strong { font-weight: 500; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.ego-opt-copy small { color: var(--muted); font-size: 11.5px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.ego-opt-check { width: 16px; text-align: center; font-weight: 700; color: var(--brand-strong); flex: none; }
.ego-picker-empty { margin: 0; padding: 10px 8px; color: var(--muted); font-size: 12.5px; text-align: center; }
</style>

<script setup>
defineProps({ name: { type: String, required: true } })
const paths = {
  refresh: 'M20 10a8 8 0 1 0-.9 6M20 4v6h-6',
  add: 'M12 4v16M4 12h16',
  settings: 'M3 7h4m5 0h9M3 17h9m5 0h4M12 7a2.5 2.5 0 1 1-5 0 2.5 2.5 0 0 1 5 0M17 17a2.5 2.5 0 1 1-5 0 2.5 2.5 0 0 1 5 0',
  search: 'M18 10.5a7.5 7.5 0 1 1-15 0 7.5 7.5 0 0 1 15 0M16 16l5 5',
  link: 'M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71',
  folder: 'M3 18V6a2 2 0 0 1 2-2h5l2 3h7a2 2 0 0 1 2 2v1M3 18l3-7h16l-3 8H4z',
  chat: 'M21 11.5a9 9 0 0 1-13.5 7.8L3 21l1.4-4.8A9 9 0 1 1 21 11.5ZM8 10h8M8 14h5',
  copy: 'M9 9h12v12H9zM15 6V3H3v12h3',
  desktop: 'M2 4h20v13H2zM12 17v4M8 21h8',
  bell: 'M4 17h16l-2-4V9a6 6 0 0 0-12 0v4zM10 20a2.5 2.5 0 0 0 4 0',
}
</script>

<template>
  <svg class="workspace-icon" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor"
    stroke-width="1.75" stroke-linecap="round" stroke-linejoin="round"><path :d="paths[name]" /></svg>
</template>

<style scoped>
.workspace-icon { width: 18px; height: 18px; flex: none; }
</style>

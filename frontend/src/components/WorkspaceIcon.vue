<script setup>
defineProps({ name: { type: String, required: true } })
const paths = {
  calendar:'M4 5h16v14H4z M8 3v4 M16 3v4 M4 10h16',
  tasks:'M8 5h13 M8 12h13 M8 19h13 M3 5h.01 M3 12h.01 M3 19h.01',
  clock:'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M12 7v5l3 2',
  database:'M3 6a9 3 0 1 0 18 0 9 3 0 1 0-18 0M3 6v12a9 3 0 0 0 18 0V6M3 12a9 3 0 0 0 18 0',
  check:'M5 12l4 4 10-11',
  plusfile:'M14 2H5a1 1 0 0 0-1 1v18a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1V8zM14 2v6h6M9 14h6m-3-3v6',
  pluscalendar:'M4 5h16a1 1 0 0 1 1 1v14a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V6a1 1 0 0 1 1-1M8 3v4M16 3v4M4 10h16M12 13v5M9.5 15.5h5',
  history:'M3 11a9 9 0 1 1 2.7 7M3 5v6h6M12 7v5l3.5 2.3',
  clockalert:'M8 2h8M12 2v3m6 2 2-2m-8 4v4l3 1.5M20 13a8 8 0 1 1-16 0 8 8 0 0 1 16 0',
  bad:'M12 8v5m0 3v.1M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0',
  arrowright:'M4 12h16m-6-6 6 6-6 6',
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

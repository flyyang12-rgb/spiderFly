<script setup>
import { computed, ref, watch } from 'vue'

const props = defineProps({
  rows: { type: Array, required: true },
  label: String, nameLabel: String, machineLabel: String,
})
const ascending = defineModel('ascending', { type: Boolean, required: true })
const page = defineModel('page', { type: Number, required: true })
const table = ref(null)
const pageSize = 8
const pageCount = computed(() => Math.max(1, Math.ceil(props.rows.length / pageSize)))
const pageRows = computed(() => {
  const start = (page.value - 1) * pageSize
  return props.rows.slice(start, start + pageSize)
})
// A refresh can remove the last page without changing the user's filters.
watch(pageCount, count => { if (page.value > count) page.value = count })
function turnPage(target) {
  if (target < 1 || target > pageCount.value) return
  page.value = target
  const top = table.value.getBoundingClientRect().top
  if (top < parseFloat(getComputedStyle(table.value).scrollMarginTop)) table.value.scrollIntoView({ block: 'start' })
}
</script>

<template>
  <section ref="table" class="panel auto-table">
    <slot name="notice" />
    <div class="plan-scroll">
      <table class="plans-table" :aria-label="label">
        <thead>
          <tr class="auto-line auto-labels">
            <th scope="col" :aria-sort="ascending ? 'ascending' : 'descending'">
              <button class="sort" type="button" @click="ascending = !ascending">定时计划 {{ ascending ? '↑' : '↓' }}</button>
            </th>
            <th scope="col">{{ nameLabel }}</th>
            <th scope="col">今日运行</th>
            <th scope="col">关联数据表</th>
            <th scope="col">{{ machineLabel }}</th>
            <th scope="col">启用状态</th>
            <th scope="col">操作</th>
          </tr>
        </thead>
        <tbody><slot :rows="pageRows" /></tbody>
      </table>
    </div>
    <slot v-if="!rows.length" name="empty" />
    <footer v-else class="pagination-bar auto-pagination">
      <slot name="count"><span role="status">共 {{ rows.length }} 条</span></slot>
      <nav v-if="pageCount > 1" :aria-label="label + '分页'">
        <button class="button secondary compact" type="button" :disabled="page === 1" @click="turnPage(page - 1)">上一页</button>
        <strong aria-live="polite" aria-atomic="true">{{ page }} / {{ pageCount }}</strong>
        <button class="button secondary compact" type="button" :disabled="page === pageCount" @click="turnPage(page + 1)">下一页</button>
      </nav>
    </footer>
  </section>
</template>

<style>
.auto-table { --board-gutter:22px; min-width:0; scroll-margin-top:16px }
.plan-scroll { container-type:inline-size }
.plans-table, .plans-table thead, .plans-table tbody { display:block; width:100%; text-align:left; border-spacing:0 }
.plans-table :is(th,td) { min-width:0; height:auto; padding:0; border:0; background:none; font:inherit; color:inherit }
.plans-table tbody tr:hover td { background:none }
.plans-table :is(.auto-title,.auto-status,.sort) { border:0; background:none; padding:0; color:inherit; cursor:pointer; text-align:left }
.plans-table {
  --plan-gap:12px;
  --plan-columns: minmax(138px,12%) minmax(0,1.7fr) minmax(132px,12%) minmax(0,1fr) 10% 90px 162px;
}
.auto-line {
  display:grid; align-items:center; padding:0 var(--board-gutter); gap:var(--plan-gap);
  grid-template-columns:var(--plan-columns);
}
.auto-labels { font-size:var(--workspace-caption); font-weight:500; min-height:46px; color:#485c51; background:#f0f4f1 }
.auto-labels th:last-child { text-align:right }
.auto-row { min-height:60px; border-top:1px solid var(--border-soft); font-size:14px; transition:background .15s }
.auto-row:hover { background:#f9fbf9 }
.auto-row .task-name-cell { display:flex; align-self:stretch }
.auto-row .trigger-cell, .auto-status .status-time, .auto-table .auto-pagination {
  font-family:var(--list-data-font); font-variant-numeric:tabular-nums;
}
.auto-row .trigger-cell { color:var(--muted); white-space:nowrap; overflow:hidden; text-overflow:ellipsis }
.auto-title { display:flex; align-items:center; gap:8px; width:100% }
.auto-title span { font-size:var(--workspace-body); font-weight:500; white-space:nowrap; overflow:hidden; text-overflow:ellipsis }
.auto-title:hover span { color:var(--brand-strong) }
.auto-status { display:inline-grid; grid-template-columns:auto auto; align-items:center; justify-items:start; gap:2px 10px; text-align:left; justify-self:start }
.auto-status .status-time { font-size:14px; font-weight:600; color:var(--ink); white-space:nowrap }
.auto-row .enabled-cell { display:flex; align-items:center }
.auto-row.abnormal { background:#fff7f5; box-shadow:inset 3px 0 #dc5149 }

.auto-empty { display:flex; align-items:center; justify-content:center; min-height:170px; font-size:14px; color:var(--muted); gap:8px }
.auto-table .auto-pagination { flex-flow:row wrap; align-items:center; gap:8px 12px; padding:10px var(--board-gutter); min-height:46px }
.auto-pagination nav { display:flex; align-items:center; margin-left:auto; gap:10px }
.auto-pagination nav strong { min-width:32px; font-weight:500 }
@container (min-width:1101px) {
  .auto-row .trigger-cell, .auto-status .status-time { font-size:15px }
}
@container (max-width:1100px) {
  .plans-table {
    --plan-columns:126px minmax(0,1.5fr) 128px minmax(0,1fr) 96px 88px 154px;
    --plan-gap:8px;
  }
  .auto-status { gap:2px 5px }
}
@container (width < 900px) {
  .plans-table .auto-labels { display:flex; min-height:38px; padding-block:0 }
  .auto-labels th:not(:first-child) { display:none }
  .auto-line {
    grid-template-columns:minmax(0,1fr) 154px 122px 156px; gap:6px 12px; padding-block:12px;
    grid-template-areas:"name trigger host enabled" "program status status actions";
  }
  .auto-row:first-child { border:0 }
  .auto-row .task-name-cell { grid-area:name }
  .auto-row .trigger-cell { grid-area:trigger; font-size:13px }
  .auto-row .host-cell { grid-area:host; font-size:13px }
  .auto-row .enabled-cell { grid-area:enabled; justify-content:flex-end }
  .auto-row .plan-time { grid-area:status }
  .auto-row .program-cell { grid-area:program }
  .auto-row .actions-cell { grid-area:actions }
}
@container (max-width:740px) {
  .auto-line {
    grid-template-columns:minmax(0,1fr) 46px minmax(100px,38%); gap:6px 10px;
    grid-template-areas:"name name enabled" "program program program" "trigger trigger host" "status actions actions";
  }
  .auto-row .host-cell { text-align:right }
  .auto-row .auto-title { gap:6px }
  .auto-title span { font-weight:600 }
  .auto-row .auto-status { display:flex; flex-wrap:wrap; align-items:center }
}
@media (max-height:760px) {
  .auto-row { min-height:56px }
}
@media (min-width:901px) and (min-height:761px) and (max-height:800px) {
  .auto-table .auto-pagination { padding-block:4px }
}
@media (min-width: 901px) and (max-height: 760px) {
  .auto-table .auto-pagination { padding-block:7px }
}
@media(max-width:1240px) { .auto-table { --board-gutter:14px } }
@media(max-width:900px) { .auto-table { --board-gutter:16px; scroll-margin-top:70px } }
@media(max-width:640px) {
  .auto-table { --board-gutter:12px }
  .auto-pagination nav { gap:6px }
  .auto-empty { min-height:120px }
}
@media(max-width:360px) { .auto-pagination .button.compact { padding-inline:6px; min-width:0 } }
</style>

import { computed, ref } from 'vue'
import { tableLabel } from './format'

// Display a single short name at rest, but always edit the original string.
export function useTableInput(tables) {
  const editing = ref(false)
  const tableInput = computed({
    get: () => editing.value ? tables.value : tableLabel(tables.value),
    set: value => { tables.value = value },
  })
  function focusTables(event) {
    editing.value = true
    // Expand before the browser sets its selection, so paste replaces the intended text.
    const input = event.target
    if (input.value !== tables.value) {
      input.value = tables.value
      input.select()
    }
  }
  function blurTables() { editing.value = false }
  return { tableInput, focusTables, blurTables }
}

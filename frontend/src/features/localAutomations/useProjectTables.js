import { ref, watch } from 'vue'
import { request } from '../../lib/api'
import { base, projectUrl, splitTables } from './watches'
import { folderTables } from './folderTables'

const canonical = path => path.replace(/[\\/]+/g, '\\').replace(/\\$/, '').toLowerCase()

export function useProjectTables(project, tables, failed) {
  const checking = ref(false), needsFolder = ref(false), note = ref('')
  const suggestion = ref(null), preview = ref(null)
  let automatic = false, edited = false, folderSignal

  function manualInput() {
    edited = true
    automatic = false
    suggestion.value = null
    note.value = ''
  }

  function apply(result) {
    tables.value = result.tables.join('、')
    automatic = true
    edited = false
    preview.value = suggestion.value = null
    note.value = result.partial ? '请核对表名' : ''
  }

  async function read(action, signal) {
    checking.value = true
    note.value = ''
    try {
      const result = await action()
      if (signal.aborted) return
      if (!result) {
        needsFolder.value = true
        return
      }
      needsFolder.value = false
      if (!result.tables.length) {
        note.value = result.partial ? '未找到表名，可手填' : '项目不涉及数据表'
        return
      }
      if (!edited && !tables.value.trim()) {
        apply(result)
        return
      }
      const old = splitTables(tables.value)
      if (old.length !== result.tables.length || !result.tables.every(t => old.includes(t))) {
        suggestion.value = result
      }
    } catch (e) {
      if (signal.aborted) return
      if (e.status === 401) failed(e)
      else if (e.status === 403 || e.status === 409) needsFolder.value = true
      else note.value = needsFolder.value ? '请核对所选文件夹' : '识别失败，可手填'
    } finally {
      if (!signal.aborted) checking.value = false
    }
  }

  // Only a path edit starts a scan. Opening a saved watch never rewrites it.
  watch(() => projectUrl(project.value) ? canonical(project.value) : '', (path, previous, onCleanup) => {
    if (automatic) tables.value = ''
    automatic = edited = false
    preview.value = suggestion.value = null
    note.value = ''
    needsFolder.value = false
    checking.value = !!path
    if (!path) return
    const controller = new AbortController()
    const signal = controller.signal
    const timer = window.setTimeout(() => read(async () => {
      // Ask the server about its own allowed paths, never send it a visiting PC's unknown path.
      const known = await request(base + '/projects', { signal })
      const match = known.find(item => canonical(item) === path)
      if (!match || signal.aborted) return null
      return request(base + '/recognize', {
        signal, method: 'POST', body: JSON.stringify({ project: match }),
      })
    }, signal), 500)
    onCleanup(() => {
      window.clearTimeout(timer)
      controller.abort()
    })
    folderSignal = signal
  }, { flush: 'sync' })

  function filesPicked(event) {
    const files = Array.from(event.target.files)
    event.target.value = ''
    if (files.length && needsFolder.value && !checking.value && folderSignal && !folderSignal.aborted) {
      read(() => folderTables(files, project.value), folderSignal)
    }
  }

  return { checking, needsFolder, note, suggestion, preview, manualInput, apply, filesPicked }
}

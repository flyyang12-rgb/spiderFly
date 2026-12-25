import { ref } from 'vue'
import { request } from './api.js'
import { copyText, projectUrl } from '../features/localAutomations/watches.js'

let capabilities
const canLaunch = ref(false)

export function getLocalT3Capabilities() {
  return capabilities ??= request('/local-t3/capabilities').then(data => {
    canLaunch.value = data.can_launch === true
    return data
  }).catch(() => ({ can_launch: false }))
}

function post(action, body) {
  return request('/local-t3/' + action, { method: 'POST', body: JSON.stringify(body) })
}

export function openProjectInT3(projectPath) {
  return post('open', { project_path: projectPath })
}

export function startT3Debug({ projectPath, taskName, contextText, title }) {
  const chars = Array.from(contextText)
  // Keep the summary and the final log lines when an unusually long error fills the request.
  const context = chars.length <= 12000 ? contextText :
    chars.slice(0, 6000).join('') + '\n…\n' + chars.slice(-5997).join('')
  return post('debug', { project_path: projectPath, task_name: taskName, context_text: context, title })
}

export function useLocalT3(showToast) {
  getLocalT3Capabilities()
  const ready = path => canLaunch.value && Boolean(projectUrl(path)) && !/[&^%!()\x7f]/.test(path)
  const debugLabel = busy => busy ? '正在发往 T3…' : '去 T3 排错'

  // Native modal dialogs sit above notices teleported to the document body.
  function notify(type, text) {
    showToast(type, text, '', { target: document.querySelector('dialog[open]') })
  }

  async function openProject(event, path) {
    if (!ready(path) || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return
    event.preventDefault()
    const fallback = event.currentTarget.href
    const copied = copyText(path)
    try {
      const result = await openProjectInT3(path)
      notify('success', '已在 T3 打开「' + result.workspace_name + '」工作台' +
        (await copied ? '（已复制任务路径）' : '（浏览器未允许复制路径）'))
    } catch (e) {
      notify('error', 'T3 跳转失败，尝试原项目链接：' + e.message)
      window.location.href = fallback
    }
  }

  async function debugProject(payload, copied, close) {
    try {
      const result = await startT3Debug(payload)
      close()
      showToast('success', '已在 T3「' + result.workspace_name + '」发起排错对话并拉起窗口')
      return true
    } catch (e) {
      notify('error', 'T3 跳转失败' + (copied ? '（已复制异常信息）' : '（未能自动复制）') + '：' + e.message)
      return false
    }
  }
  return { ready, openProject, debugProject, debugLabel }
}

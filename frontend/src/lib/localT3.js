import { nextTick, ref } from 'vue'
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

export function openProjectInT3(projectPath) {
  return request('/local-t3/open', { method: 'POST', body: JSON.stringify({ project_path: projectPath }) })
}

export function buildT3DebugPrompt(projectPath, contextText) {
  const prompt = '项目目录：' + projectPath + '\n' +
    '请先阅读上述项目目录下的 `AGENTS.md`，结合以下 SpiderFly 运行异常与日志定位原因并给出修复方案' +
    '（未经我确认前不要擅自发版或重跑任务）：\n\n' + contextText
  if (prompt.length <= 12000) return prompt
  // Keep the summary and final log lines without splitting surrogate pairs.
  return prompt.slice(0, 6000).replace(/[\uD800-\uDBFF]$/, '') + '\n…\n' +
    prompt.slice(-5997).replace(/^[\uDC00-\uDFFF]/, '')
}

export function useLocalT3(showToast) {
  getLocalT3Capabilities()
  const ready = path => canLaunch.value && Boolean(projectUrl(path))
  const debugLabel = busy => busy ? '正在打开 T3…' : '去 T3 排错'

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

  async function debugProject(projectPath, contextText, { active, close, manual }) {
    const prompt = buildT3DebugPrompt(projectPath, contextText)
    const copied = await copyText(prompt)
    if (!active()) return
    let result, error
    try {
      result = await openProjectInT3(projectPath)
    } catch (e) {
      error = e
    }
    if (!active()) return
    if (!copied) {
      manual(prompt)
      await nextTick()
    }
    if (error) {
      notify('error', 'T3 打开失败' + (copied ? '（异常与排错指令已复制）' : '（未能自动复制，请手动复制）') + '：' + error.message)
      return
    }
    const opened = '已在 T3 打开「' + result.workspace_name + '」工作台'
    if (!copied) {
      notify('error', opened + '，请手动复制异常与排错指令')
      return
    }
    close()
    showToast('success', opened + '，异常与排错指令已复制，直接 Ctrl+V 发送')
  }
  return { ready, openProject, debugProject, debugLabel }
}

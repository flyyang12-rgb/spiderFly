import { nextTick, ref } from 'vue'
import { unknownFailure } from './today.js'
import { request } from './api.js'
import { copyText, plainText, projectUrl } from '../features/localAutomations/watches.js'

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

export function hasValidAnalysis(value) {
  const summary = plainText(value)
  return Boolean(summary && summary !== unknownFailure)
}

export function buildT3OpenPrompt(projectPath) {
  return '先读 AGENTS.md\n目录：' + projectPath
}

function formatDebugDetails({ analysis, reason, excerpt, shadowbot }) {
  const summary = plainText(analysis ?? reason).replace(/[\r\n]+/g, ' ')
  const log = plainText(excerpt)
  if (hasValidAnalysis(summary)) {
    return '异常：' + summary + (shadowbot && log ? '\n日志：\n' + log : '')
  }
  return log ? '日志：\n' + log : '异常：' + unknownFailure
}

export function buildT3DebugPrompt(projectPath, details) {
  const shadowbot = details?.shadowbot
  const prompt = [
    '按 AGENTS.md 修复异常，验证前不发业务通知，通过后发布并补发通知。',
    projectPath ? '目录：' + projectPath : '任务：' + plainText(details?.name).replace(/[\r\n]+/g, ' '),
    ...(shadowbot && projectPath && details.name ? ['应用：' + plainText(details.name).replace(/[\r\n]+/g, ' ')] : []),
    formatDebugDetails(typeof details === 'string' ? { analysis: details } : details),
  ].join('\n')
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
  function notify(type, text, target = document.querySelector('dialog[open]')) {
    showToast(type, text, '', { target, singleLine: true })
  }

  const switched = (result, action) => '已切「' + result.workspace_name + '」频道，' + action

  async function openProject(event, path) {
    if (!projectUrl(path) || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return
    if (!canLaunch.value) {
      void copyText(buildT3OpenPrompt(path))
      return
    }
    event.preventDefault()
    const fallback = event.currentTarget.href
    const copied = copyText(buildT3OpenPrompt(path))
    try {
      const result = await openProjectInT3(path)
      notify('success', switched(result, await copied ? '请 Ctrl+V' : '路径复制失败'))
    } catch (e) {
      notify('error', 'T3 打开失败：' + e.message)
      window.location.href = fallback
    }
  }

  async function debugProject(projectPath, details, { active, close, manual }) {
    const prompt = buildT3DebugPrompt(projectPath, details)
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
      notify('error', 'T3 打开失败' + (copied ? '（指令已复制）' : '（请手动复制）') + '：' + error.message)
      return
    }
    if (!copied) {
      notify('error', switched(result, '请手动复制'))
      return
    }
    close()
    notify('success', switched(result, '请 Ctrl+V'), null)
  }
  return { ready, openProject, debugProject, debugLabel }
}

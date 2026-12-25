import { nextTick, ref } from 'vue'
import { unknownFailure } from './today.js'
import { request } from './api.js'
import { copyText, plainText, projectUrl, timeText } from '../features/localAutomations/watches.js'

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

function formatDebugDetails({ name, source, time, machine, status, tables = [], analysis, reason, excerpt }) {
  const date = timeText(time, true)
  const tableNames = tables.map(plainText).filter(Boolean).join('、')
  const meta = [source, date !== '—' && date, machine, status, tableNames && '数据表：' + tableNames]
    .map(plainText).filter(Boolean).join('，')
  const summary = plainText(analysis || reason).replace(/[\r\n]+/g, ' ')
  const log = plainText(excerpt)
  return [
    '任务：' + plainText(name) + (meta ? '（' + meta + '）' : ''),
    hasValidAnalysis(summary) || !log ? '初步分析：' + (summary || unknownFailure) : '日志：\n' + log,
  ].filter(Boolean).join('\n')
}

export function buildT3DebugPrompt(projectPath, details) {
  const prompt = [
    '按项目 AGENTS.md 排查并修复异常；验证通过前不发业务通知，通过后发布并补发通知。',
    '项目目录：' + projectPath,
    typeof details === 'string' ? details : formatDebugDetails(details),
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

// Keep the script's output intact. Only omit a platform summary if the same
// reason is already visible, including a reason prefixed by a log label.
function containsReason(text, reason) {
  if (!text || !reason) return false
  const output = text.replace(/\r\n/g, '\n').trim()
  const message = reason.replace(/\r\n/g, '\n').trim()
  if (!message) return false
  if (output === message || ('\n' + output + '\n').includes('\n' + message + '\n')) return true
  return output.split('\n').some(line => line.trimEnd().endsWith(message)
    && /[:：]\s*$/.test(line.trimEnd().slice(0, -message.length)))
}

export function missingReason(reason, blocks) {
  if (!reason?.trim() || blocks.some(block => containsReason(block.text, reason))) return ''
  return reason
}

export function remoteLogBlocks(events = []) {
  const blocks = []
  for (const event of events) {
    const text = event.text || ''
    const previous = blocks.at(-1)
    const stream = event.kind === 'stdout' || event.kind === 'stderr'
    if (stream && previous?.kind === event.kind && previous.end + 1 === event.seq) {
      previous.text += text
      previous.end = event.seq
      continue
    }
    if ((event.kind === 'finished' || event.kind === 'uncertain') && event.status !== 'succeeded'
        && text.trim() && !missingReason(text, blocks)) continue
    blocks.push({ seq: event.seq, end: event.seq, kind: event.kind, status: event.status, text })
  }
  return blocks.filter(block => block.text.trim() || ['started', 'finished', 'uncertain'].includes(block.kind))
}

export function localErrorLog(detail, resultMessage = '') {
  const { stderr, stdout, error_message } = detail
  const reason = missingReason(error_message, [
    { text: stderr }, { text: stdout }, { text: resultMessage },
  ])
  return [reason, stderr].filter(Boolean).join('\n')
}

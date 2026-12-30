// The board gets a short reading. Keep the original error for the run log and T3.
export function watchBrief(reason, detail, original = '') {
  if (detail?.steps?.length) {
    const items = detail.steps.map(({ label, message }) => {
      const hint = message === '请确认账号已登录，并有权查看这张报表' || message === '请检查登录和权限'
        ? '需核对登录和权限' : message
      if (hint === '部分数据未入库') return label + '有数据未入库'
      return label + (hint === '需核对登录和权限' ? '' : ' ') + hint
    })
    return { message: items.join('，') }
  }
  // Controllers predating the short report template still return the long note.
  if (detail?.message) {
    if (/^等待商品效果报表超时，已检查 \d+ 次$/.test(detail.message)) {
      return { message: '商品效果报表超时', note: '没找到可下载的新报表' }
    }
    return detail
  }

  const text = (reason || '').trim()
  const suffix = /（([^（）\n]+)）$/u.exec(text)
  const hasNote = suffix && !(original || '').includes(suffix[0])
  const message = hasNote ? text.slice(0, suffix.index) : text
  const note = hasNote ? suffix[1] : ''
  // Only rewrite complete, known messages. Preserve additional errors and explicit verification requests.
  if (/^未确认[^，,。；;\n]{1,60}店京准通登录态及原生请求客户端[，,]\s*请先执行\s*Chrome\s*登录$/i.test(message)) {
    return { message: '京准通登录状态未确认' }
  }
  if (/^商智登录已提交[，,]\s*等待目标自营店超时$/.test(message)) {
    return { message: '商智已提交登录，确认自营店超时' }
  }
  if (/^等待(?:手机|短信|手机短信)验证码超时$/.test(message)) {
    return { message: '没等到手机验证码' }
  }
  if (/^(?:HTTP(?: Error)?\s+429|HTTP\/[12]\.[01] 429)(?:\s*:?\s*Too Many Requests)?$/i.test(message)) {
    return { message: 'HTTP 429', note: '请求太频繁' }
  }
  if (!note || message.includes(note) || /这不代表|并不意味着|建议|可能|疑似|原因不明/.test(note)) return { message }
  return { message, note }
}

export function briefText(brief) {
  return brief.note ? brief.message + '（' + brief.note + '）' : brief.message
}

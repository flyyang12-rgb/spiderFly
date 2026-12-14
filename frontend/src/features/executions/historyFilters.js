import { shanghaiDateKey } from '../../lib/format.js'

export function emptyHistoryFilters() {
  return { task_name: '', host: 'all', status: 'all', requester: '', dateRange: 'all', date_from: '', date_to: '' }
}

// Keep the preset separate from the concrete dates so a custom range stays fixed.
export function historyDates(filters, now = Date.now()) {
  const { dateRange, date_from, date_to } = filters
  if (dateRange === 'custom') return { date_from, date_to }
  const days = { today: 0, yesterday: 1, week: 6 }[dateRange]
  if (days == null) return { date_from: '', date_to: '' }
  const from = shanghaiDateKey(now - days * 86400000)
  return { date_from: from, date_to: dateRange === 'week' ? shanghaiDateKey(now) : from }
}

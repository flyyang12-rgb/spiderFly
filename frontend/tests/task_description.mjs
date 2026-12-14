import assert from 'node:assert/strict'
import { test } from 'node:test'
import { tableLabel } from '../src/lib/format.js'
import { descriptionFields, taskDescription, taskDetailFields } from '../src/features/taskCenter/taskDescription.js'

test('任务详情只呈现一次目录、表名和计划，编辑保留原始时间', () => {
  const description = '项目目录　D:\\工作\\Project_15\n关联数据　demo.public.reviews\n定时计划　每天7 点采集昨日评价\n知识库　https://example.org/docs'
  const task = { description, trigger_type: 'daily', trigger_config: { time: '07:00' } }
  assert.deepEqual(taskDetailFields(task), {
    project: 'D:\\工作\\Project_15', tables: ['demo.public.reviews'], purpose: '采集昨日评价',
  })
  assert.equal(task.description, description)
  assert.ok(descriptionFields(task.description).purpose.startsWith('每天7 点'))
})

test('仅去掉与当前执行设置相同的时间，兼容自动生成的说明和多行备注', () => {
  for (const [trigger_type, trigger_config, prefix] of [
    ['daily', { time: '07:00' }, '北京时间 每日 07:00，'],
    ['daily', { time: '07:03' }, '每天 7 点 3 分'],
    ['weekly', { weekdays: [1,7], time: '09:05' }, '每周一、日 9 点 5 分'],
    ['monthly', { day: 1, time: '08:00' }, '每月 1 日 8 点'],
    ['monthly', { day: 'last', time: '03:45' }, '每月最后一天 3 点 45 分'],
    ['interval', { value: 10, unit: 'minutes' }, '每 10 分钟'],
    ['cron', { expression: '0 7 * * *' }, '按计划 0 7 * * * '],
    ['manual', {}, '手动'],
  ]) {
    const description = prefix + '导出日报\n当日无数据时跳过\n入库表'
    assert.equal(taskDetailFields({ description, trigger_type, trigger_config }).purpose,
      '导出日报\n当日无数据时跳过', prefix)
  }
})

test('不删业务时间、冲突计划、非计划文字，也不把无表标记当成任务说明', () => {
  const daily = description => taskDetailFields({ description, trigger_type: 'daily', trigger_config: { time: '07:00' } }).purpose
  for (const text of ['每天 7 点前完成', '每天7点半统计', '每天7点30分统计', '每天7点至9点处理',
    '每天8点采集评价', '按计划导出数据', '手动确认订单', '导出每天 7 点的库存']) {
    assert.equal(daily(text), text)
  }
  assert.equal(daily('每天 7 点\n入库表'), '')
  assert.equal(daily('项目目录　demo\n关联数据表　demo.public.x'), '')
})

test('保留两行说明和完整表名，不展示旧版链接', () => {
  const href = 'https://example.org/kb/20_PG写入策略.md#默认字段'
  const result = taskDescription('每天生成订单。\r\n入库表　sample.public.orders\r\n知识库　' + href)
  assert.deepEqual(result, { body: '每天生成订单。\n入库表　sample.public.orders', tables: ['sample.public.orders'] })
  assert.deepEqual(taskDescription(result.body), result)
})

test('没有入库表时留空，不猜测普通说明中的表名', () => {
  for (const note of [null, '', '只读 demo.public.logs', '只导出文件\n入库表\n知识库']) {
    assert.deepEqual(taskDescription(note).tables, [])
  }
  assert.equal(taskDescription('查询入库表数量。\n按天导出。').body, '查询入库表数量。\n按天导出。')
})

test('按独立行读取多个表，兼容冒号，重复值只显示一次', () => {
  assert.deepEqual(taskDescription('入库表：a.b.c\n入库表 a.b.c、b.d.e\n关联数据表: f.g').tables,
    ['a.b.c', 'b.d.e', 'f.g'])
})

test('普通知识库引用和非网页地址仅显示文字', () => {
  for (const label of ['本地文档', 'file:///test.md', 'javascript:void(0)']) {
    const line = '知识库　' + label
    assert.deepEqual(taskDescription(line), { body: line, tables: [] })
  }
})

test('单表显示末段，多表隐藏 public 前缀，原始值不变', () => {
  const one = ['warehouse.public.orders']
  assert.equal(tableLabel(one), 'orders')
  assert.deepEqual(one, ['warehouse.public.orders'])
  assert.equal(tableLabel('public.orders'), 'orders')
  assert.equal(tableLabel('orders'), 'orders')
  assert.equal(tableLabel([]), '')
  assert.equal(tableLabel(['a.public.orders', 'b.public.items']), 'orders、items')
  assert.equal(tableLabel('public.orders, demo.PUBLIC.reviews，audit.events'), 'orders, reviews，audit.events')
  assert.equal(tableLabel('a.public.orders\npublic.items'), 'orders\nitems')
  assert.equal(tableLabel('notpublic.orders、public.items'), 'notpublic.orders、items')
  assert.equal(tableLabel('a.orders，b.orders'), 'a.orders，b.orders')
})

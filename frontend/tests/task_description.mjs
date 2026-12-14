import assert from 'node:assert/strict'
import { test } from 'node:test'
import { tableLabel } from '../src/lib/format.js'
import { taskDescription } from '../src/features/taskCenter/taskDescription.js'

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

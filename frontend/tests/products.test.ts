import test from 'node:test'
import assert from 'node:assert/strict'
import type { Issue, Override, Plan, ScanItem } from '../src/types.ts'
import { consistentIssues, groupProducts, localImageWarning, pickProducts, relevantOverrides, validStartNumber } from '../src/products.ts'

function image(product: string, number: number | null, seq: number, name = '1.jpg'): ScanItem {
  return {
    product_path: product, product_number: number, scan_item_id: String(seq), sequence: seq, bytes: 42, modified_at: '',
    relative_path: product + '/' + name, output_relative_path: product + '/产品成图/' + seq + '.png', existing: 'new',
  }
}

test('collect all products in backend file order, including IDs from later pages', () => {
  const files = Array.from({ length: 400 }, (_, index) => {
    const id = Math.floor(index / 8) + 1
    return image('商品' + id, id, index + 1, 'IMG' + index + '.jpg')
  })
  files[398]!.existing = 'verified'
  files[399]!.existing = 'protected'
  const products = groupProducts(files, 400)
  assert.equal(products.length, 50)
  assert.equal(products[49]?.path, '商品50')
  assert.equal(products[49]?.verified, 1)
  assert.equal(products[49]?.protected, 1)
  assert.deepEqual(products.flatMap(item => item.files), files)
  assert.throws(() => groupProducts(files.slice(0, 200), 400))
  assert.throws(() => groupProducts([files[0]!, files[0]!], 2))
})

test('invert selections in scan order and never expand a partial selection after rescanning', () => {
  const original = [image('2', 2, 1), image('10', 10, 2), image('11', 11, 3)]
  const products = groupProducts(original, original.length)
  assert.deepEqual(pickProducts(products, null), ['2', '10', '11'])
  assert.deepEqual(pickProducts(products, ['11', '2'], true), ['10'])
  assert.deepEqual(pickProducts(products, [], false), [])
  const rescanned = groupProducts([...original.slice(1), image('12', 12, 4)], 3)
  assert.deepEqual(pickProducts(rescanned, ['2', '11']), ['11'])
  assert.deepEqual(pickProducts(rescanned, ['2']), [])
})

test('send only applicable overrides, preserving excluded and removed subfolder drafts', () => {
  const products = groupProducts([image('A', 1, 1, 'inner/foo.jpg'), image('A2', 2, 2)], 2)
  const overrides: Record<string, Override> = {}
  for (const relative_path of ['A', 'A/inner', 'A/old', 'A2']) {
    overrides[relative_path] = { relative_path, background: { mode: 'inherit' }, logo: { mode: 'none' }, watermark: { mode: 'inherit' } }
  }
  assert.deepEqual(relevantOverrides(overrides, ['A'], products).map(i => i.relative_path), ['A', 'A/inner'])
  assert.deepEqual(relevantOverrides(overrides, ['A2'], products).map(i => i.relative_path), ['A2'])
  assert.equal(relevantOverrides(overrides, null, []).length, 4)
})

test('only isolate item-level image failures, never auto-approve overlay warnings or conflicts', () => {
  const issue: Issue = { issue_id: 'a', code: 'INVALID_IMAGE', scope: 'item', severity: 'warning', message: '', field: null, relative_path: 'p/a.jpg' }
  assert.equal(localImageWarning(issue), true)
  assert.equal(localImageWarning({ ...issue, scope: 'plan' }), false)
  assert.equal(localImageWarning({ ...issue, severity: 'blocking' }), false)
  assert.equal(localImageWarning({ ...issue, code: 'OPAQUE_OVERLAY' }), false)
  assert.equal(localImageWarning({ ...issue, code: 'OUTPUT_CONFLICT' }), false)
  const plan = { summary: { existing_count: 1 }, issue_counts: { warning: 1, blocking: 0, info: 1 } } as Plan
  const existing: Issue = { ...issue, issue_id: 'b', code: 'PRODUCT_EXISTS', severity: 'info' }
  assert.equal(consistentIssues(plan, [issue, existing]), true)
  assert.equal(consistentIssues(plan, [existing]), false)
  assert.equal(consistentIssues(plan, [issue, { ...existing, code: 'PRODUCT_PROTECTED' }]), false)
})

test('numbering accepts the backend integer range only', () => {
  for (const number of [1, 42, 999999]) assert.ok(validStartNumber(number))
  for (const invalid of [undefined, '', '001', 0, -1, 1000000, 0.2, Infinity]) assert.ok(!validStartNumber(invalid))
})

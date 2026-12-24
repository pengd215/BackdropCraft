import test from 'node:test'
import assert from 'node:assert/strict'
import { previewScope } from '../src/materialScope.ts'
import type { Materials, Override } from '../src/types.ts'

const defaults: Materials = { background: { kind: 'solid', color: '#FFFFFF' }, logo: { asset_id: 'logo' }, watermark: null }
const overrides: Record<string, Override> = {
  鞋子: { relative_path: '鞋子', background: { mode: 'set', value: { kind: 'solid', color: '#DFE9F4' } }, logo: { mode: 'none' }, watermark: { mode: 'inherit' } },
  '鞋子/男款': { relative_path: '鞋子/男款', background: { mode: 'inherit' }, logo: { mode: 'set', value: { asset_id: 'special' } }, watermark: { mode: 'inherit' } },
}
test('nested folders inherit each role from its closest configured parent', () => {
  const result = previewScope('鞋子/男款/新品', defaults, overrides)
  assert.deepEqual(result.sources, { background: '鞋子', logo: '鞋子/男款', watermark: '.' })
  assert.deepEqual(result.materials.logo, { asset_id: 'special' })
  assert.deepEqual(result.materials.background, { kind: 'solid', color: '#DFE9F4' })
  assert.equal(previewScope('鞋子/女款', defaults, overrides).materials.logo, null)
})
test('defaults stay intact for the root, unrelated folders and lookalike names', () => {
  for (const name of ['.', '鞋子配件', 'constructor', '__proto__']) {
    assert.deepEqual(previewScope(name, defaults, overrides).materials, defaults)
  }
  assert.equal(defaults.logo?.asset_id, 'logo')
})

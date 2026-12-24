import test from 'node:test'
import assert from 'node:assert/strict'
import { jobDateRange } from '../src/dateRange.ts'

test('same day includes the whole local day through the next midnight', () => {
  for (const day of ['2026-03-08', '2026-11-01', '2024-02-29', '2026-12-31']) {
    const [year, month, date] = day.split('-').map(Number)
    assert.deepEqual(jobDateRange(day, day), {
      created_from: new Date(year, month - 1, date).toISOString(),
      created_before: new Date(year, month - 1, date + 1).toISOString(),
    })
  }
})

test('empty, one-sided and reversed date filters', () => {
  assert.deepEqual(jobDateRange('', ''), { created_from: undefined, created_before: undefined })
  assert.equal(jobDateRange('2026-01-02', '')?.created_from, new Date(2026, 0, 2).toISOString())
  assert.equal(jobDateRange('', '2026-01-02')?.created_before, new Date(2026, 0, 3).toISOString())
  assert.equal(jobDateRange('2026-01-03', '2026-01-02'), null)
})

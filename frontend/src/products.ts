import type { Issue, ScanItem, Override, Plan } from './types'

export interface Product {
  path: string
  number: number | null
  files: ScanItem[]
  verified: number
  protected: number
}

export function groupProducts(files: ScanItem[], expected: number): Product[] {
  const seen = new Set<string>()
  const products = new Map<string, Product>()
  if (files.length !== expected) throw new Error('Product scan count mismatch')
  for (const file of files) {
    if (!file.product_path || !file.output_relative_path || seen.has(file.scan_item_id)) {
      throw new Error('Incomplete product scan')
    }
    seen.add(file.scan_item_id)
    let product = products.get(file.product_path)
    if (!product) {
      product = { path: file.product_path, number: file.product_number ?? null, files: [], verified: 0, protected: 0 }
      products.set(product.path, product)
    }
    product.files.push(file)
    if (file.existing === 'verified') product.verified++
    if (file.existing === 'protected') product.protected++
  }
  return Array.from(products.values())
}

// Product batches isolate unreadable images. Overlay warnings still require manual consent.
const localImageErrors = new Set(['INVALID_IMAGE', 'UNSUPPORTED_IMAGE_FORMAT', 'UPLOAD_TOO_LARGE', 'PIXEL_LIMIT_EXCEEDED', 'INPUT_UNREADABLE', 'PRODUCT_DIRECTORY_UNAVAILABLE'])
export function localImageWarning(issue: Issue) {
  return issue.scope === 'item' && issue.severity === 'warning' && localImageErrors.has(issue.code)
}

export function validStartNumber(value: unknown) {
  return typeof value === 'number' && Number.isInteger(value) && value >= 1 && value <= 999999
}

export function pickProducts(products: Product[], paths: string[] | null, invert = false) {
  const selected = paths === null ? null : new Set(paths)
  return products.filter(product => !selected || selected.has(product.path) !== invert).map(product => product.path)
}

export function relevantOverrides(overrides: Record<string, Override>, selected: string[] | null, products: Product[]) {
  const paths = selected === null ? null : new Set(selected)
  const entries = Object.values(overrides)
  if (!paths || !entries.length) return entries
  const parents = new Set<string>()
  for (const product of products) {
    if (!paths.has(product.path)) continue
    for (const file of product.files) {
      let parent = file.relative_path
      while (parent.includes('/')) {
        parent = parent.slice(0, parent.lastIndexOf('/'))
        if (parents.has(parent)) break
        parents.add(parent)
      }
    }
  }
  return entries.filter(entry => parents.has(entry.relative_path))
}

export function consistentIssues(plan: Plan, issues: Issue[]) {
  if (issues.filter(issue => issue.severity === 'warning').length !== plan.issue_counts.warning
      || issues.filter(issue => issue.severity === 'blocking').length !== plan.issue_counts.blocking
      || issues.filter(issue => issue.severity === 'info').length !== plan.issue_counts.info) return false
  return (plan.summary?.existing_count ?? 0) === issues.filter(i => i.code === 'PRODUCT_EXISTS').length
    && (plan.summary?.protected_count ?? 0) === issues.filter(i => i.code === 'PRODUCT_PROTECTED').length
}

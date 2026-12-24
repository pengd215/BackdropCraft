import type { Materials, Override, Role } from './types'

// Each role inherits independently. The checked plan remains authoritative.
export function previewScope(path: string, defaults: Materials, overrides: Record<string, Override>) {
  const materials = { ...defaults }
  const sources: Record<Role, string> = { background: '.', logo: '.', watermark: '.' }
  let current = ''
  if (path !== '.') for (const part of path.split('/')) {
    current = current ? current + '/' + part : part
    if (!Object.hasOwn(overrides, current)) continue
    const rules = overrides[current]!
    if (rules.background.mode === 'set') {
      materials.background = rules.background.value
      sources.background = current
    }
    for (const role of ['logo', 'watermark'] as const) {
      const rule = rules[role]
      if (rule.mode === 'inherit') continue
      materials[role] = rule.mode === 'none' ? null : rule.value
      sources[role] = current
    }
  }
  return { materials, sources }
}

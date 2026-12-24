export type UpdatePreferences = { automatic: boolean; skipped: string | null }
export type Release = {
  tag: string
  channel: 'preview' | 'stable' | 'unknown'
  date: string
  notes: string
  installer: { name: string; size: number } | null
}
export type UpdateState = {
  current: string
  preferences: UpdatePreferences
  latest: string | null
  recent: string | null
  checked_at: number | null
  source: 'api' | 'feed' | null
  offline: boolean
  releases: Release[]
}

export const releasePage = 'https://github.com/pengd215/BackdropCraft/releases'

export function recommended(state: UpdateState) {
  const stable = state.releases.filter(r => r.channel === 'stable')
  const newest = stable.find(r => r.installer) ?? stable[0]
  return newest?.tag === state.preferences.skipped ? undefined : newest
}

// Only split explicit language headings. Preserve unstructured notes verbatim as text.
export function releaseNotes(body: string, locale: string) {
  const sections = body.split(/^##[ \t]+(中文|简体中文|zh-CN|English|en)[ \t]*\r?$/gmi)
  if (sections.length === 1) return body.trim()
  for (let i = 1; i < sections.length; i += 2) {
    if ((locale === 'en') === /^en(glish)?$/i.test(sections[i]!) && sections[i + 1]?.trim()) {
      return sections[i + 1]!.trim()
    }
  }
  return sections[2]?.trim() || body.trim()
}

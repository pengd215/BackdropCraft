// Inputs are local calendar days. The API uses an exclusive upper instant.
function midnight(day: string, next = false) {
  if (!day) return undefined
  const date = new Date(day + 'T00:00:00')
  if (Number.isNaN(date.getTime())) return undefined
  if (next) date.setDate(date.getDate() + 1)
  return date.toISOString()
}

export function jobDateRange(from: string, through: string) {
  const created_from = midnight(from)
  const created_before = midnight(through, true)
  if ((from && !created_from) || (through && !created_before)
      || (created_from && created_before && created_from >= created_before)) return null
  return { created_from, created_before }
}

let seen: string | null = null
let on = false

export function runReadingOn(): boolean {
  if (typeof document === 'undefined') return false
  const text = document.getElementById('agnes-bootstrap')?.textContent ?? ''
  if (text === seen) return on
  seen = text
  try {
    const parsed = text
      ? (JSON.parse(text) as { switches?: { agents_inbox_next?: unknown } })
      : null
    on = parsed?.switches?.agents_inbox_next === true
  } catch {
    on = false
  }
  return on
}

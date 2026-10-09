// One date style for the whole page, with an explicit locale so it never
// depends on the browser's language.
const LOCALE = 'en-GB'

function parse(iso: string | null | undefined): Date | null {
  if (!iso) return null
  // The server stores UTC; a timestamp without a zone designator is read as UTC
  // rather than as the browser's local time.
  const hasZone = /(?:Z|[+-]\d{2}:?\d{2})$/.test(iso)
  const date = new Date(hasZone || !iso.includes('T') ? iso : `${iso}Z`)
  return Number.isNaN(date.getTime()) ? null : date
}

/** “6 Oct” — request blocks and “Who can use it”. */
export function formatDay(iso: string | null | undefined): string {
  const date = parse(iso)
  return date ? date.toLocaleDateString(LOCALE, { day: 'numeric', month: 'short' }) : ''
}

/** “6 Oct 2026, 14:05” — the history timeline. */
export function formatDateTime(iso: string | null | undefined): string {
  const date = parse(iso)
  if (!date) return ''
  const day = date.toLocaleDateString(LOCALE, { day: 'numeric', month: 'short', year: 'numeric' })
  const time = date.toLocaleTimeString(LOCALE, {
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  })
  return `${day}, ${time}`
}

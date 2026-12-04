import { clock, shortDate, toDate } from '../../patterns/moment'
import { pluralWord, pluralize } from '../../patterns/pluralize'
import type { AppTrust } from './useAppTrust'

/** Where a trust message sends the person: the app's page that explains the failure, or its data sources. */
export type TrustLink = 'details' | 'sources'

export type TrustView =
  | { kind: 'none' }
  /** Old data: the numbers show, with one line on what's old. */
  | { kind: 'stale'; text: string; link: TrustLink | null }
  /** Not ready: the page is covered until the person chooses to see the numbers anyway. */
  | {
      kind: 'stop'
      title: string
      message: string
      reasons: string[]
      more: number
      link: TrustLink | null
    }
  /** Not ready, numbers shown on purpose: the bar stays above them. */
  | { kind: 'not_ready'; text: string; link: TrustLink | null }

const MONTHS = [
  'January',
  'February',
  'March',
  'April',
  'May',
  'June',
  'July',
  'August',
  'September',
  'October',
  'November',
  'December',
]

/** "November", or "November 2025" when it isn't this year. */
export function monthWord(period: string, now: Date = new Date()): string {
  const match = /^(\d{4})-(\d{2})$/.exec(period)
  if (!match) return 'this month'
  const name = MONTHS[Number(match[2]) - 1] ?? 'this month'
  return Number(match[1]) === now.getFullYear() ? name : `${name} ${match[1]}`
}

const possessive = (month: string) => `${month}'s`
const sentence = (text: string) => text.charAt(0).toUpperCase() + text.slice(1)

/** "A", "A and B", "A, B and C", "A, B and 3 more". */
export function joinNames(names: string[]): string {
  if (names.length <= 1) return names[0] ?? ''
  if (names.length <= 3) return `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`
  return `${names.slice(0, 2).join(', ')} and ${names.length - 2} more`
}

// "Journal" reads "journal" mid-sentence; "VAT ledger" stays as it is.
const lower = (label: string) =>
  /^[A-Z][a-z]/.test(label) ? label.charAt(0).toLowerCase() + label.slice(1) : label

function whenImported(value: string | null | undefined, now: Date): string | null {
  const at = toDate(value)
  return at ? `${shortDate(at, now)} at ${clock(at)}` : null
}

function staleText(trust: AppTrust, month: string, now: Date): string {
  const tables = trust.stale_tables ?? []
  const names = joinNames(tables.map((table) => lower(table.label)))
  if (tables.length === 0)
    return `${possessive(month)} data wasn't imported recently. Newer postings may be missing.`
  const dates = tables
    .map((table) => toDate(table.last_import))
    .filter((at): at is Date => at !== null)
    .sort((a, b) => a.getTime() - b.getTime())
  const oldest = dates[0] ? whenImported(dates[0].toISOString(), now) : null
  if (tables.length === 1)
    return oldest
      ? `${possessive(month)} ${names} was last imported on ${oldest}. Postings after that aren't in these numbers yet.`
      : `${possessive(month)} ${names} wasn't imported recently. Newer postings may be missing.`
  return oldest
    ? `${possessive(month)} ${names} are old. The oldest was imported on ${oldest}. Newer postings aren't in these numbers yet.`
    : `${possessive(month)} ${names} weren't imported recently. Newer postings may be missing.`
}

function missingText(trust: AppTrust, month: string): string {
  const names = (trust.missing ?? []).map((item) => item.label)
  const verb = pluralWord(names.length, 'has', 'have')
  return `${joinNames(names)} ${verb} no ${month} data yet`
}

const checks = (count: number) => pluralize(count, 'data check')

/**
 * What the page shows for the app's answer, in the person's words. The app's own reason is written
 * for agents and never shown; the sentences come from its fields.
 */
export function trustView(
  trust: AppTrust | null | undefined,
  { shownAnyway = false, now = new Date() }: { shownAnyway?: boolean; now?: Date } = {},
): TrustView {
  if (!trust || !trust.applies || !trust.verdict || trust.verdict === 'ok') return { kind: 'none' }
  const month = monthWord(trust.period, now)
  const details = trust.details_tab ? 'details' : null
  const sources = trust.sources_tab ? 'sources' : null
  if (trust.verdict === 'stale')
    return { kind: 'stale', text: sentence(staleText(trust, month, now)), link: sources }
  const failed = trust.failed_count ?? 0
  const missing = (trust.missing ?? []).length > 0
  if (failed > 0) {
    const reasons = [
      ...(missing ? [`${missingText(trust, month)}.`] : []),
      ...(trust.reasons ?? []),
    ]
    const shown = reasons.slice(0, 3)
    if (shownAnyway)
      return {
        kind: 'not_ready',
        text: `${checks(failed)} failed for ${month}. These numbers could be wrong.`,
        link: details ?? sources,
      }
    return {
      kind: 'stop',
      title: sentence(`${possessive(month)} numbers aren't ready`),
      message: `${checks(failed)} failed, so the numbers on this page could be wrong.`,
      reasons: shown,
      more: Math.max(0, failed + (missing ? 1 : 0) - shown.length),
      link: details ?? sources,
    }
  }
  if (!missing && !trust.no_data) {
    // Blocked without a reason the app named: say so plainly and send people to its close page.
    if (shownAnyway)
      return {
        kind: 'not_ready',
        text: sentence(
          `${possessive(month)} data didn't pass the app's check. These numbers could be wrong.`,
        ),
        link: details ?? sources,
      }
    return {
      kind: 'stop',
      title: sentence(`${possessive(month)} numbers aren't ready`),
      message: "The app's data check didn't pass, so the numbers on this page could be wrong.",
      reasons: [],
      more: 0,
      link: details ?? sources,
    }
  }
  const message = missing
    ? `${missingText(trust, month)}, so this page would be incomplete.`
    : `No company has ${month} data yet, so this page would be empty.`
  if (shownAnyway)
    return {
      kind: 'not_ready',
      text: missing
        ? `${missingText(trust, month)}. These numbers are incomplete.`
        : sentence(`${possessive(month)} books haven't arrived yet. These numbers are incomplete.`),
      link: sources ?? details,
    }
  return {
    kind: 'stop',
    title: sentence(`${possessive(month)} books haven't arrived yet`),
    message,
    reasons: [],
    more: 0,
    link: sources ?? details,
  }
}

/** What kind of problem a Not ready month has, so choosing to see it anyway doesn't cover a different one later. */
export function trustBlockKind(trust: AppTrust | null | undefined): string | null {
  if (!trust?.applies || trust.verdict !== 'blocked') return null
  return (trust.failed_count ?? 0) > 0 ? 'checks' : 'books'
}

/** The button that goes where a trust message sends the person. */
export const TRUST_LINK_LABEL: Record<TrustLink, string> = {
  details: 'See what failed',
  sources: 'See data sources',
}

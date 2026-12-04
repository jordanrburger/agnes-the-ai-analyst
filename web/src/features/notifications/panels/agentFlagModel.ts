import type { components } from '../../../api/schema'
import { formatMoney } from '../../../patterns/numberFormat'

export type AgentFlag = components['schemas']['FlagOut']
type FlagAmount = components['schemas']['FlagAmount']

export const BLOCKS_CLOSE_WORD = 'Blocks the close'

/** How urgent a flag is, the same on every surface: it blocks the close, it needs a person's decision, or neither. */
export type FlagSeverity = 'blocks' | 'decide'

export const SEVERITY_WORD: Record<FlagSeverity, string> = {
  blocks: BLOCKS_CLOSE_WORD,
  decide: 'Needs a decision',
}

export function flagSeverity(flag: AgentFlag | null | undefined): FlagSeverity | null {
  if (!flag || flag.state !== 'open') return null
  if (flag.blocks_close) return 'blocks'
  // An action about a whole report (one company's findings to accept), not a single figure.
  return flag.kind === 'action' && flag.report && !flag.line ? 'decide' : null
}

export function flagDocuments(flag: AgentFlag): string[] {
  if (flag.documents?.length) return flag.documents
  return flag.document_number ? [flag.document_number] : []
}

export function amountText(amount: FlagAmount): string {
  const whole = Number.isInteger(amount.value)
  const text = formatMoney(amount.value, amount.currency, {
    digits: whole ? 0 : 2,
    minDigits: whole ? 0 : 2,
    // A cost or a result is written as the app writes it; only a negative carries a sign.
    signed: amount.value < 0,
    narrow: true,
  })
  // The app writes money with the symbol against the number (Kč253,000), whatever the locale spaces.
  return text.replace(/^([+\u2212]?)([^\d\s+\u2212]+)\s+(?=\d)/u, '$1$2')
}

export function amountsLine(flag: AgentFlag): string | null {
  const amounts = flag.amounts ?? []
  return amounts.length ? amounts.map(amountText).join(' / ') : null
}

export function thingLine(flag: AgentFlag): string | null {
  const [first, ...rest] = flagDocuments(flag)
  const parts: string[] = []
  const company = flag.entity_label ?? flag.entity
  if (company) parts.push(company)
  if (first) parts.push(rest.length ? `${first} +${rest.length}` : first)
  if (flag.check) parts.push(flag.check)
  return parts.length ? parts.join(' · ') : null
}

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

/** A flag's `YYYY-MM` period as "November 2026". */
export function monthLabel(period: string | null | undefined): string | null {
  const match = /^(\d{4})-(\d{2})$/.exec(period ?? '')
  const month = match ? MONTHS[Number(match[2]) - 1] : undefined
  return match && month ? `${month} ${match[1]}` : null
}

/** The agent's first sentence, for a one-line reason under a title. */
export function firstSentence(text: string | null | undefined, max = 90): string {
  const sentence = (text ?? '').split(/(?<=[.!?])\s/)[0]?.trim() ?? ''
  return sentence.length > max ? `${sentence.slice(0, max - 1).trimEnd()}…` : sentence
}

export function reportName(flag: AgentFlag): string | null {
  return flag.report_label ?? flag.report ?? null
}

const APP_VIEW = '/apps/view/'

function here(): string {
  return typeof window === 'undefined' ? 'https://agnes.invalid' : window.location.origin
}

/** An app page link, relative or a full link to this instance, as `/apps/view/…?…#…`; null for any other link. */
export function appPath(href: string | null | undefined): string | null {
  if (!href) return null
  let url: URL
  try {
    url = new URL(href, here())
  } catch {
    return null
  }
  if (url.origin !== here() || !url.pathname.startsWith(APP_VIEW)) return null
  return `${url.pathname}${url.search}${url.hash}`
}

/** An app page opened from a flag carries the flag's id, so the app view can show why you're there. */
export function withFlag(href: string, flagId: string): string {
  const path = appPath(href)
  if (path === null) return href
  const hashAt = path.indexOf('#')
  const bare = hashAt >= 0 ? path.slice(0, hashAt) : path
  const hash = hashAt >= 0 ? path.slice(hashAt) : ''
  if (/[?&]flag=/.test(bare)) return path
  return `${bare}${bare.includes('?') ? '&' : '?'}flag=${encodeURIComponent(flagId)}${hash}`
}

export function flagAction(flag: AgentFlag): { label: string; href: string } | null {
  const href = flag.action?.link ?? flag.link
  if (flag.action && href) return { label: flag.action.label, href: withFlag(href, flag.id) }
  const report = flag.report_label
  if (flag.link)
    return {
      label: report ? `Show in ${report}` : 'Open the page',
      href: withFlag(flag.link, flag.id),
    }
  return null
}

/** The question "Ask about this" starts in the app's own chat: the flag, where it sits, and what to do. */
export function askText(flag: AgentFlag): string {
  const where = [
    flag.entity_label ?? flag.entity,
    [reportName(flag), flag.line].filter(Boolean).join(' › '),
  ]
    .filter(Boolean)
    .join(', ')
  return `About the flag “${flag.title}”${where ? ` (${where})` : ''}: what does it mean, and what should I do?`
}

/** The flag's app page with the question waiting in its Ask chat, or null when the flag doesn't point into an app. */
export function askHref(flag: AgentFlag, link?: string | null): string | null {
  const base = appPath(link ?? flag.action?.link ?? flag.link)
  if (!base) return null
  const url = new URL(base, 'https://agnes.invalid')
  url.searchParams.set('ask', askText(flag))
  url.searchParams.set('flag', flag.id)
  return `${url.pathname}${url.search}`
}

/** Where in an app a flag points: the app, its page (tab) and the company, when its link is an app page. */
export function flagPage(flag: AgentFlag): FlagPage | null {
  return pageOf(flag, flag.action?.link ?? flag.link)
}

export type FlagPage = { slug: string; tab: string | null; entity: string | null; href: string }

export function flagPageOn(
  flag: AgentFlag,
  slug: string,
  tab: string | null,
  defaultTab: string | null = null,
  anyTab = false,
): FlagPage | null {
  const here = [flag.action?.link, flag.link]
    .map((link) => pageOf(flag, link))
    .filter(
      (page): page is FlagPage =>
        page !== null && page.slug === slug && (anyTab || (page.tab ?? defaultTab) === tab),
    )
  return here.find((page) => page.entity) ?? here[0] ?? null
}

function decodeSlug(raw: string): string {
  try {
    return decodeURIComponent(raw)
  } catch {
    return ''
  }
}

function pageOf(flag: AgentFlag, link: string | null | undefined): FlagPage | null {
  const base = appPath(link)
  if (!base) return null
  const url = new URL(base, 'https://agnes.invalid')
  const slug = decodeSlug(url.pathname.slice(APP_VIEW.length).split('/')[0] ?? '')
  if (!slug) return null
  return {
    slug,
    tab: url.searchParams.get('tab'),
    // A statement link names the company as `entity`, a close link as `focus`.
    entity: url.searchParams.get('entity') ?? url.searchParams.get('focus'),
    href: withFlag(`${url.pathname}${url.search}`, flag.id),
  }
}

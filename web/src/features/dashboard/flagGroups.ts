import { appPath, monthLabel, type AgentFlag } from '../notifications/panels/agentFlagModel'
import type { DayItem } from './dayModel'

type InboxDay = Extract<DayItem, { kind: 'inbox' }>

/** Close flags for the same report and month, one per company and check: shown together on Home. */
export type FlagGroup = {
  key: string
  /** "Month-end close · November 2026" */
  title: string
  agentName: string
  items: InboxDay[]
  flags: AgentFlag[]
  blockers: number
  /** Where the whole report opens: the flags' shared link without the company it was scoped to. */
  href: string | null
  hrefLabel: string
  /** The app the flags point into and the report and month, for the app's own progress. */
  app: string | null
  report: string
  period: string
  /** "November month-end close" */
  heading: string
}

/** The flags agents raised about single figures and pages, shown together under From your agents. */
export type AgentFlagsGroup = { items: InboxDay[]; flags: AgentFlag[] }

export { monthLabel }

export type WaitingEntry =
  | { kind: 'item'; item: DayItem }
  | { kind: 'group'; group: FlagGroup }
  | { kind: 'agents'; agents: AgentFlagsGroup }

const APP_VIEW = /^\/apps\/view\/([^/?#]+)/

/** The app a link opens, from `/apps/view/<slug>?…`. */
export function appOf(href: string | null | undefined): string | null {
  const match = APP_VIEW.exec(appPath(href) ?? '')
  if (!match?.[1]) return null
  try {
    return decodeURIComponent(match[1])
  } catch {
    return null
  }
}

const reportLink = (flag: AgentFlag) =>
  appOf(flag.link) ? flag.link : (flag.action?.link ?? flag.link)

// Params that scope a link to one company or line; the report itself opens without them.
const SCOPE_PARAMS = ['entity', 'line', 'month', 'document', 'ask', 'focus', 'show', 'pick', 'flag']

function reportHref(flags: AgentFlag[]): string | null {
  const links = flags
    .map((flag) => {
      const link = reportLink(flag)
      return appPath(link) ?? link
    })
    .filter((l): l is string => !!l)
  if (links.length === 0) return null
  const [path, query = ''] = (links[0] ?? '').split('?')
  if (links.some((l) => l.split('?')[0] !== path)) return null
  const params = new URLSearchParams(query)
  for (const name of SCOPE_PARAMS) params.delete(name)
  const rest = params.toString()
  return rest ? `${path}?${rest}` : (path ?? null)
}

// Per-company status for a whole report (the close: one flag per company) groups; a finding about
// one figure (it names a statement line) stands on its own.
// "Month-end close" reads "month-end close" mid-sentence; "CFO pack" stays as it is.
const inSentence = (label: string) =>
  label.length > 1 && label.charAt(1) === label.charAt(1).toLowerCase()
    ? label.charAt(0).toLowerCase() + label.slice(1)
    : label

function closeKey(flag: AgentFlag): string | null {
  if (!flag.report || !flag.period || flag.line || !(flag.entity ?? flag.entity_label)) return null
  return `${flag.report}|${flag.period}`
}

const flagApp = (flag: AgentFlag) => appOf(reportLink(flag))

export function companyCount(flags: AgentFlag[]): number {
  return new Set(flags.map((flag) => flag.entity ?? flag.entity_label).filter(Boolean)).size
}

/**
 * Waiting-on-you entries with the per-company flags for one report and month folded into a single
 * group, placed where its first flag would have been. One blocked company is a close card too.
 */
export function groupWaiting(
  items: DayItem[],
  flags: ReadonlyMap<string, AgentFlag> | undefined,
): WaitingEntry[] {
  const flagOf = (item: DayItem): AgentFlag | undefined =>
    item.kind === 'inbox' && item.item.kind === 'agent_flag' && item.item.target_id
      ? flags?.get(item.item.target_id)
      : undefined
  const appsByClose = new Map<string, Set<string>>()
  for (const item of items) {
    const flag = flagOf(item)
    const close = flag ? closeKey(flag) : null
    const app = flag && close ? flagApp(flag) : null
    if (close && app) appsByClose.set(close, (appsByClose.get(close) ?? new Set()).add(app))
  }
  const groupKey = (flag: AgentFlag): string | null => {
    const close = closeKey(flag)
    if (!close) return null
    const apps = appsByClose.get(close)
    const app = flagApp(flag) ?? (apps?.size === 1 ? [...apps][0] : null)
    return `${close}|${app ?? ''}`
  }
  const members = new Map<string, InboxDay[]>()
  for (const item of items) {
    const flag = flagOf(item)
    const key = flag ? groupKey(flag) : null
    if (key && item.kind === 'inbox') members.set(key, [...(members.get(key) ?? []), item])
  }
  const entries: WaitingEntry[] = []
  const placed = new Set<string>()
  let agents: AgentFlagsGroup | null = null
  for (const item of items) {
    const flag = flagOf(item)
    const key = flag ? groupKey(flag) : null
    const group = key ? members.get(key) : undefined
    if (flag && item.kind === 'inbox' && (!key || !group)) {
      // Every other flag joins one From your agents card, placed where the first of them was.
      if (!agents) {
        agents = { items: [], flags: [] }
        entries.push({ kind: 'agents', agents })
      }
      agents.items.push(item)
      agents.flags.push(flag)
      continue
    }
    if (!key || !group || !flag) {
      entries.push({ kind: 'item', item })
      continue
    }
    if (placed.has(key)) continue
    placed.add(key)
    const groupFlags = group.map(flagOf).filter((f): f is AgentFlag => !!f)
    const report = flag.report_label ?? flag.report ?? 'Report'
    const month = monthLabel(flag.period)
    entries.push({
      kind: 'group',
      group: {
        key,
        title: month ? `${report} · ${month}` : report,
        agentName: flag.agent.name,
        items: group,
        flags: groupFlags,
        blockers: companyCount(groupFlags.filter((f) => f.blocks_close)),
        href: reportHref(groupFlags),
        hrefLabel: `Open the ${inSentence(report)}`,
        app: appOf(reportHref(groupFlags)),
        report: flag.report ?? '',
        period: flag.period ?? '',
        heading: month ? `${month.split(' ')[0]} ${inSentence(report)}` : report,
      },
    })
  }
  return entries
}

/** How many waiting items the entries hold (a group counts each of its flags). */
export const entryItems = (entry: WaitingEntry): DayItem[] =>
  entry.kind === 'group'
    ? entry.group.items
    : entry.kind === 'agents'
      ? entry.agents.items
      : [entry.item]

export const entryCount = (entries: WaitingEntry[]) =>
  entries.reduce((sum, entry) => sum + entryItems(entry).length, 0)

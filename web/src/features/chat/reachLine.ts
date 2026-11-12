import type { ResourceKind } from '../../patterns/ResourceChip'
import type { AgentReachBlock, ConnectionIssue, LandingCapabilities } from './landingApi'

export interface ReachLink {
  href: string
  label: string
}

export type ReachLine =
  | { kind: 'none' }
  | { kind: 'note'; text: string; link: ReachLink | null }
  | { kind: 'chips'; lead: string | null; items: ReachChip[]; more: number; marks: string[] }

export interface ReachChip {
  kind: ResourceKind
  name: string
}

const chipKind = (kind: string): ResourceKind =>
  kind === 'data_package' ? 'data' : kind === 'memory_domain' ? 'memory' : 'collection'

interface Named {
  name: string
}

export const listNames = (items: readonly Named[]) => {
  const names = items.map((item) => item.name).filter(Boolean)
  if (names.length <= 1) return names[0] ?? 'it'
  return `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`
}

const CHOOSE_DATA: ReachLink = { href: '/agents', label: 'Choose data' }
const CHECK_SOURCE: ReachLink = { href: '/admin/data-sources', label: 'Check the source' }

const note = (text: string, link: ReachLink | null = null): ReachLine => ({
  kind: 'note',
  text,
  link,
})

export const connectionIssuesLine = (issues: readonly ConnectionIssue[]): ReachLine => {
  const expired = issues.filter((issue) => issue.state === 'expired')
  const shown = expired.length ? expired : issues
  const verb = shown.length > 1 ? 'aren’t' : 'isn’t'
  return note(
    `${listNames(shown)} ${expired.length ? 'sign-in expired' : `${verb} connected for you`}`,
    {
      href: shown[0]?.href ?? '/me/connections',
      label: expired.length ? 'Reconnect' : 'Connect',
    },
  )
}

const allLead = (caps: LandingCapabilities) =>
  caps.tables_total !== 0
    ? 'Everything you can reach'
    : caps.is_admin
      ? 'Nothing connected yet'
      : 'Nothing shared with you yet'

export const reachLine = (
  block: AgentReachBlock | null,
  caps: LandingCapabilities,
  brand: string,
): ReachLine => {
  const isAdmin = caps.is_admin
  const items = block?.reach ?? []
  const state = block?.state ?? null
  const byStatus = (status: string) => items.filter((item) => item.status === status)
  const unreadable = byStatus('source_unreadable')
  const revoked = byStatus('not_granted')
  const empty = byStatus('no_tables')
  const ready = byStatus('ready')
  const withheld = block ? block.blocked : items.length - ready.length

  const signIn = (list: readonly Named[], total: number) =>
    total > list.length
      ? `${brand} can't sign in to ${total} sources right now`
      : `${brand} can't sign in to ${listNames(list)} right now`

  if (!block?.scoped) {
    return {
      kind: 'chips',
      lead: allLead(caps),
      items: [],
      more: 0,
      marks: isAdmin && unreadable.length ? [signIn(unreadable, withheld)] : [],
    }
  }

  switch (state) {
    case 'scope_gone':
      return note('Some attached data is no longer available.', CHOOSE_DATA)
    case 'all_revoked': {
      const notInherited = byStatus('not_agent_granted')
      if (notInherited.length) {
        return note(
          withheld > notInherited.length
            ? "This agent can't reach its data, though you can — an agent only gets what your groups are granted."
            : `This agent can't reach ${listNames(notInherited)}, though you can — an agent only gets what your groups are granted.`,
          isAdmin ? { href: '/admin/access', label: 'Check access' } : null,
        )
      }
      return note(
        withheld > revoked.length
          ? 'You no longer have access to the data this agent uses.'
          : `You no longer have access to the data this agent uses — ${listNames(revoked)}.`,
        CHOOSE_DATA,
      )
    }
    case 'scope_opaque':
      return note('Narrowed to specific tables.', { href: '/agents', label: 'See its data' })
    case 'nothing_attached':
      return { kind: 'none' }
    case 'scope_empty':
      return note('Its data has no tables yet.', CHOOSE_DATA)
    case 'all_blocked':
      if (isAdmin && unreadable.length) {
        return note(
          withheld > unreadable.length
            ? `${brand} can't sign in to some of its sources right now.`
            : `${brand} can't sign in to ${listNames(unreadable)} right now.`,
          CHECK_SOURCE,
        )
      }
      return isAdmin
        ? note("Its data isn't available right now.", CHECK_SOURCE)
        : note("Its data isn't available right now. Ask your admin to check the source.")
  }

  const marks = [
    ...(revoked.length ? [`${listNames(revoked)} no longer shared with you`] : []),
    ...(isAdmin && unreadable.length ? [signIn(unreadable, unreadable.length)] : []),
    ...(isAdmin && empty.length ? [`${listNames(empty)} still empty`] : []),
  ]
  return {
    kind: 'chips',
    lead: null,
    items: ready.map((item) => ({ kind: chipKind(item.kind), name: item.name })),
    more: block.reach_more,
    marks,
  }
}

export const BLOCKED_STATE_HINT: Readonly<Record<string, string>> = {
  scope_gone: 'no data',
  scope_empty: 'no data',
  all_blocked: 'data unavailable',
  all_revoked: 'no access',
  scope_opaque: 'specific tables',
}

export const CANNOT_REACH_DATA: ReadonlySet<string> = new Set([
  'scope_gone',
  'scope_empty',
  'all_blocked',
  'all_revoked',
])

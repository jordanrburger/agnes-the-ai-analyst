import type { components } from '../../api/schema'
import { builderRetiredIn } from './retired'
import { readBootstrap } from '../../bootstrap'
import { avatarStateFor, type AgentAvatarState } from '../../patterns/AgentAvatar'
import type { Facet, IndexGroup } from '../../patterns'
import { SHARING_DECLINED, SHARING_PENDING } from '../../patterns/sharing'
import { needsYouWords, STATUS_WORDS, type StatusTone } from '../../patterns/statusWords'
import { pluralWord } from '../../patterns/pluralize'

export type AgentsIndex = components['schemas']['AgentsIndexResponse']
export type AgentIndexRow = components['schemas']['AgentIndexRow']

export type AgentStatusKey = 'running' | 'failed' | 'attention' | 'paused' | 'draft' | 'ready'

export interface AgentStatus {
  key: AgentStatusKey
  tone: StatusTone
  label: string
  avatar: AgentAvatarState
}

export const isRecipient = (a: AgentIndexRow) => a.ownership.kind === 'shared' && !a.mine

const status = (key: AgentStatusKey, tone: StatusTone): AgentStatus => ({
  key,
  tone,
  label: STATUS_WORDS[tone],
  avatar: avatarStateFor(tone),
})

export const faceState = (s: AgentStatus): AgentAvatarState =>
  s.tone === 'running' || s.tone === 'stuck' ? 'working' : 'idle'

const calm = (s: AgentStatus): AgentStatus => ({ ...s, avatar: faceState(s) })

export function agentStatus(a: AgentIndexRow): AgentStatus {
  const s = ownStatus(a)
  return isRecipient(a) ? calm(s) : s
}

export function runOutcome(a: AgentIndexRow): 'success' | 'error' | null {
  if (a.running) return null
  return a.failed ? 'error' : 'success'
}

export function agentStatusLabel(a: AgentIndexRow, s: AgentStatus = agentStatus(a)): string {
  const base = statusWordsFor(s, a.asking)
  const live: StatusTone | null = a.stuck ? 'stuck' : a.running ? 'running' : null
  return live && s.tone !== 'running' && s.tone !== 'stuck'
    ? `${base} · ${STATUS_WORDS[live]}`
    : base
}

export interface AgentStatusFacts {
  asking: number
  failed: boolean
  stuck: boolean
  running: boolean
  unavailable: boolean
  published: boolean
}

export function statusFromFacts(f: AgentStatusFacts): AgentStatus {
  if (f.asking > 0) return status('attention', 'needs-you')
  if (f.failed) return status('failed', 'failed')
  if (f.stuck) return status('running', 'stuck')
  if (f.running) return status('running', 'running')
  if (f.unavailable) return status('paused', 'unavailable')
  if (!f.published) return status('draft', 'draft')
  return status('ready', 'ready')
}

export function statusWordsFor(s: AgentStatus, asking: number): string {
  return s.key === 'attention' ? needsYouWords(asking) : s.label
}

function ownStatus(a: AgentIndexRow): AgentStatus {
  return statusFromFacts({
    asking: a.asking,
    failed: a.failed,
    stuck: a.stuck,
    running: a.running,
    unavailable: a.ownership.kind === 'shared' && !a.ownership.owner_active,
    published: a.status === 'ready',
  })
}

const PROBLEMS: ReadonlySet<StatusTone> = new Set(['needs-you', 'failed', 'stuck'])

export const hasProblem = (a: AgentIndexRow) => PROBLEMS.has(agentStatus(a).tone)

export const needsYou = (a: AgentIndexRow) => hasProblem(a)

export const isUnpublished = (a: AgentIndexRow) => a.status !== 'ready' && !a.is_default

export interface ShareMarker {
  tone: 'waiting' | 'declined'
  label: string
}

export function shareMarker(a: AgentIndexRow): ShareMarker | null {
  if (isRecipient(a) || !a.sharing) return null
  const declined = a.sharing.rejected.filter(Boolean)
  if (declined.length)
    return { tone: 'declined', label: `${SHARING_DECLINED}: ${declined.join(', ')}` }
  const waiting = a.sharing.pending.filter(Boolean)
  if (waiting.length) return { tone: 'waiting', label: `${SHARING_PENDING}: ${waiting.join(', ')}` }
  return null
}

export function agentDisplayName(a: AgentIndexRow, brand: string): string {
  if (a.is_default) return brand
  return a.name || 'Untitled agent'
}

export function searchText(a: AgentIndexRow, brand = ''): string {
  return [
    a.is_default ? brand : '',
    a.name,
    a.role,
    a.ownership.owner_name,
    ...a.ownership.via_groups,
    ...a.ingredients,
  ]
    .filter(Boolean)
    .join(' ')
    .toLowerCase()
}

export function matchesAgent(a: AgentIndexRow, term: string, brand = ''): boolean {
  const words = term.trim().toLowerCase().split(/\s+/).filter(Boolean)
  if (words.length === 0) return true
  const text = searchText(a, brand)
  return words.every((word) => text.includes(word))
}

export const DEFAULT_AGENT_ROLE = 'Every chat starts here'

export function agentSubtitle(a: AgentIndexRow): string | null {
  return a.is_default ? DEFAULT_AGENT_ROLE : (a.role ?? null)
}

export const OWNER_MINE = 'Mine'
export const OWNER_SHARED = 'Shared with me'

export const AGENT_FACETS: Facet<AgentIndexRow>[] = [
  {
    key: 'status',
    label: 'Status',
    values: (a) => {
      const s = agentStatus(a)
      return needsYou(a) && s.tone !== 'needs-you'
        ? [s.label, STATUS_WORDS['needs-you']]
        : [s.label]
    },
    order: (
      ['ready', 'running', 'stuck', 'needs-you', 'failed', 'draft', 'unavailable'] as const
    ).map((tone) => STATUS_WORDS[tone]),
  },
  {
    key: 'owner',
    label: 'Owner',
    values: (a) => [isRecipient(a) ? OWNER_SHARED : OWNER_MINE],
    order: [OWNER_MINE, OWNER_SHARED],
  },
]

export type AgentView = 'all' | 'scheduled' | 'needs_you' | 'templates'

export const AGENT_VIEWS: readonly { value: AgentView; label: string }[] = [
  { value: 'all', label: 'All' },
  { value: 'needs_you', label: 'Needs you' },
  { value: 'scheduled', label: 'Scheduled' },
  { value: 'templates', label: 'Templates' },
]

export const agentTabs = (templates: boolean) =>
  templates ? AGENT_VIEWS : AGENT_VIEWS.filter((v) => v.value !== 'templates')

export function toAgentView(v: string | undefined): AgentView | undefined {
  if (v === 'attention') return 'needs_you'
  return AGENT_VIEWS.find((x) => x.value === v)?.value
}

export function inView(a: AgentIndexRow, view: AgentView, scheduled: ReadonlySet<string>): boolean {
  if (view === 'scheduled') return scheduled.has(a.id)
  if (view === 'needs_you') return needsYou(a)
  if (view === 'templates') return false
  return true
}

export type AgentGrouping = 'stage' | 'owner' | 'none'
export type AgentOrdering = 'name' | 'status' | 'recent'

export const GROUPINGS = [
  { value: 'none', label: 'None' },
  { value: 'stage', label: 'By status' },
  { value: 'owner', label: 'By owner' },
] as const

export const ORDERINGS = [
  { value: 'name', label: 'Name' },
  { value: 'status', label: 'Status, then name' },
  { value: 'recent', label: 'Recently changed' },
] as const

export function orderAgents(
  rows: AgentIndexRow[],
  ordering: AgentOrdering,
  brand = '',
): AgentIndexRow[] {
  const byName = (x: AgentIndexRow, y: AgentIndexRow) =>
    agentDisplayName(x, brand).localeCompare(agentDisplayName(y, brand), undefined, {
      sensitivity: 'base',
    })
  const sorted =
    ordering !== 'recent'
      ? [...rows].sort(byName)
      : [...rows].sort(
          (x, y) => (y.updated_at ?? '').localeCompare(x.updated_at ?? '') || byName(x, y),
        )
  return sorted
}

export const listsAsDraft = (a: AgentIndexRow) => isUnpublished(a) && !needsYou(a)

function urgency(a: AgentIndexRow): number {
  const tone = agentStatus(a).tone
  if (tone === 'needs-you') return 0
  if (tone === 'failed') return 1
  if (tone === 'running' || tone === 'stuck') return 2
  return 3
}

export function arrangeAgents(
  rows: AgentIndexRow[],
  showDrafts = true,
  ordering: AgentOrdering = 'name',
): AgentIndexRow[] {
  const shown = rows.filter((a) => showDrafts || !listsAsDraft(a))
  if (ordering === 'recent') return shown
  const settled = shown.filter((a) => !listsAsDraft(a))
  const rest = ordering === 'status' ? settled.sort((x, y) => urgency(x) - urgency(y)) : settled
  return [...rest, ...shown.filter(listsAsDraft)]
}

const LOUD: ReadonlySet<StatusTone> = new Set([
  'needs-you',
  'failed',
  'running',
  'stuck',
  'unavailable',
])

export function rowStatus(a: AgentIndexRow): { tone: StatusTone; label: string } | null {
  const status = agentStatus(a)
  if (!LOUD.has(status.tone)) return null
  return {
    tone: status.tone,
    label: statusWordsFor(status, a.asking),
  }
}

export const agentProblem = (a: AgentIndexRow) => (hasProblem(a) ? rowStatus(a) : null)

export function groupAgents(
  rows: AgentIndexRow[],
  grouping: AgentGrouping,
): IndexGroup<AgentIndexRow>[] | undefined {
  if (grouping === 'none') return undefined
  if (grouping === 'owner') {
    const owners = new Map<string, AgentIndexRow[]>()
    for (const a of rows.filter(isRecipient)) {
      const owner = a.ownership.owner_name || 'Someone else'
      owners.set(owner, [...(owners.get(owner) ?? []), a])
    }
    const mine = rows.filter((a) => !isRecipient(a))
    return [
      ...(mine.length ? [{ key: 'mine', label: 'Mine', rows: mine }] : []),
      ...[...owners.entries()]
        .sort(([x], [y]) => x.localeCompare(y))
        .map(([owner, list]) => ({ key: `owner:${owner}`, label: `From ${owner}`, rows: list })),
    ]
  }
  const buckets = new Map<string, AgentIndexRow[]>()
  for (const a of rows) {
    const key = statusGroup(a)
    buckets.set(key, [...(buckets.get(key) ?? []), a])
  }
  return STATUS_GROUPS.flatMap(([key, label]) => {
    const list = buckets.get(key)
    return list?.length ? [{ key, label, rows: list }] : []
  })
}

const STATUS_GROUPS = [
  ['needs', STATUS_WORDS['needs-you']],
  ['failed', STATUS_WORDS.failed],
  ['stuck', STATUS_WORDS.stuck],
  ['running', STATUS_WORDS.running],
  ['unavailable', STATUS_WORDS.unavailable],
  ['rest', ''],
  ['drafts', 'Drafts'],
] as const

function statusGroup(a: AgentIndexRow): (typeof STATUS_GROUPS)[number][0] {
  const tone = agentStatus(a).tone
  if (tone === 'needs-you') return 'needs'
  if (listsAsDraft(a)) return 'drafts'
  if (tone === 'failed' || tone === 'stuck' || tone === 'running' || tone === 'unavailable')
    return tone
  return 'rest'
}

export function builderRetired(): boolean {
  try {
    return builderRetiredIn(readBootstrap().switches)
  } catch {
    return false
  }
}

export function settingsHref(
  a: Pick<AgentIndexRow, 'id'>,
  section?: string,
  extra: Record<string, string> = {},
): string {
  if (builderRetired()) {
    const kept = new URLSearchParams({
      open: a.id,
      ...(extra.schedule ? { schedule: extra.schedule } : {}),
    })
    return `/agents?${kept.toString()}`
  }
  const query = new URLSearchParams({ open: a.id, ...(section ? { section } : {}), ...extra })
  return `/agents/build?${query.toString()}`
}

export function chatHref(a: AgentIndexRow): string | null {
  return a.slug ? `/chat?agent=${encodeURIComponent(a.slug)}` : null
}

export function answerHref(
  agent: Pick<AgentIndexRow, 'slug'>,
  question: string | null | undefined,
  about: { schedule?: string; runUrl?: string } = {},
): string | null {
  if (!agent.slug) return null
  const where = about.schedule ? ` in “${about.schedule}”` : ''
  const link = about.runUrl ? `\nThe run: ${about.runUrl}` : ''
  const q = question ? `You asked me${where}: “${question}”${link}\n\nMy answer: ` : ''
  return `/chat?agent=${encodeURIComponent(agent.slug)}${q ? `&q=${encodeURIComponent(q)}` : ''}`
}

type DuplicatedAgent = components['schemas']['DuplicatedAgentOut']

const LEFT_OUT_NOUN: Record<string, [string, string]> = {
  data_package: ['data package', 'data packages'],
  memory_domain: ['memory domain', 'memory domains'],
  collection: ['collection', 'collections'],
  table: ['table', 'tables'],
  connection: ['connection', 'connections'],
  skill: ['skill', 'skills'],
}

const howMany = (n: number) => (n === 1 ? 'one' : String(n))

function leftOutPart(type: string, count: number): string {
  if (type === 'missing')
    return `${howMany(count)} attached ${pluralWord(count, 'item that no longer exists', 'items that no longer exist')}`
  const [one, many] = LEFT_OUT_NOUN[type] ?? ['item', 'items']
  return `${howMany(count)} ${pluralWord(count, one, many)} you can’t access`
}

function naturalList(parts: string[]): string {
  if (parts.length <= 1) return parts.join('')
  return `${parts.slice(0, -1).join(', ')} and ${parts[parts.length - 1]}`
}

export function copyMadeWords(copy: DuplicatedAgent): { text: string; leftOut: boolean } {
  const made = `Made your own copy, “${copy.name}”.`
  const parts = (copy.dropped ?? [])
    .filter((d) => d.count > 0)
    .map((d) => leftOutPart(d.type, d.count))
  if (parts.length === 0 && copy.dropped_items <= 0) return { text: made, leftOut: false }
  const left =
    parts.length > 0
      ? `Left out: ${naturalList(parts)}.`
      : `Left out: ${howMany(copy.dropped_items)} attached ${pluralWord(copy.dropped_items, 'item')} you can’t access.`
  const fix = builderRetired()
    ? 'Add your own data with Add in its Works with.'
    : 'Attach your own data in Edit agent.'
  return { text: `${made} ${left} ${fix}`, leftOut: true }
}

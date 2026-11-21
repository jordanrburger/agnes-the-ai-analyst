import { z } from 'zod'
import type { ToolsSnapshot } from './useChatSession'
import { pluralWord } from '../../patterns/pluralize'

const CONNECTIONS_HREF = '/settings/connections'
const NEEDS_YOU_HREF = '/settings/connections?view=attention'
const DISMISSED_KEY = 'agnes-chat-tools-note-dismissed-v2'
const DISMISSED_MAX = 200
const NAMED_SOURCES = 2

const POLICY_CODES: ReadonlySet<string> = new Set([
  'mutating_not_allowed',
  'mutating_not_allowed_for_you',
  'approval_required',
  'approval_ambiguous',
])

export interface ToolsSummary {
  text: string
  link: { label: string; href: string } | null
  connectSource: string | null
  details: string
  agent: string
  problems: string[]
}

type Limited = NonNullable<ToolsSnapshot['tools_limited']>[number]

const counts = (t: Limited) => !POLICY_CODES.has(t.code ?? '')

const toolLines = (snapshot: ToolsSnapshot): string[] => {
  const hidden = snapshot.tools_hidden_unavailable ?? 0
  return [
    ...(snapshot.tools_unavailable ?? []).map(
      (t) =>
        `Not available: ${t.name || 'a tool'} (${t.source_name || 'a connection you cannot see'}) - ${t.detail || t.reason || ''}`,
    ),
    ...(snapshot.tools_limited ?? [])
      .filter(counts)
      .map(
        (t) =>
          `Limited: ${t.name || 'a tool'} (${t.source_name || 'a connection you cannot see'}) - ${[t.message, t.remedy].filter(Boolean).join(' ') || t.code || ''}`,
      ),
    ...(hidden > 0
      ? [
          `${hidden} more ${pluralWord(hidden, 'tool is', 'tools are')} unavailable; the agent's owner can say why.`,
        ]
      : []),
  ]
}

const sourcesOf = (rows: readonly Limited[]): { id: string | null; name: string }[] => {
  const seen = new Map<string, { id: string | null; name: string }>()
  rows.forEach((t, at) => {
    const key = t.source_id ?? `unidentified-${at}`
    if (!seen.has(key)) seen.set(key, { id: t.source_id ?? null, name: t.source_name || 'A connection' })
  })
  return [...seen.values()]
}

const notConnectedText = (names: readonly string[]): string => {
  if (names.length === 1) return `${names[0]} isn’t connected yet`
  if (names.length <= NAMED_SOURCES) return `${names.join(' and ')} aren’t connected yet`
  const more = names.length - NAMED_SOURCES
  return `${names.slice(0, NAMED_SOURCES).join(', ')} and ${more} more aren’t connected yet`
}

const today = () => new Date().toISOString().slice(0, 10)

export const toolsSummary = (
  snapshot: ToolsSnapshot | null,
  isDefaultAgent: boolean,
): ToolsSummary | null => {
  if (!snapshot?.tools_check || isDefaultAgent || snapshot.tools_scope === 'all') return null
  const agent = snapshot.agent_id ?? ''
  if (snapshot.tools_check === 'failed') {
    return {
      text: 'Couldn’t check which tools this agent can use',
      link: null,
      connectSource: null,
      details:
        'The check failed when this conversation started. A tool may still work when it’s needed.',
      agent,
      problems: [`failed:${today()}`],
    }
  }
  const unavailable = snapshot.tools_unavailable ?? []
  const limited = (snapshot.tools_limited ?? []).filter(counts)
  const hidden = snapshot.tools_hidden_unavailable ?? 0
  if (unavailable.length === 0 && limited.length === 0 && hidden === 0) return null
  const details = toolLines(snapshot).join('; ')
  const problems = [
    ...new Set([
      ...unavailable.map((t) => `${t.source_id ?? ''}:${t.reason ?? ''}`),
      ...limited.map((t) => `${t.source_id ?? ''}:${t.code ?? ''}`),
      ...(hidden > 0 ? ['hidden'] : []),
    ]),
  ].sort()
  const notConnected = sourcesOf(limited.filter((t) => t.code === 'credential_missing'))
  if (notConnected.length > 0) {
    const only = notConnected.length === 1 ? notConnected[0] : undefined
    const more = limited.length > 0 && limited.some((t) => t.code !== 'credential_missing')
    const text = notConnectedText(notConnected.map((s) => s.name))
    return {
      text:
        more || unavailable.length > 0 || hidden > 0
          ? `${text}, and some other tools aren’t available to you`
          : text,
      link: {
        label: 'Connect',
        href: only?.id
          ? `${CONNECTIONS_HREF}?source=${encodeURIComponent(only.id)}`
          : NEEDS_YOU_HREF,
      },
      connectSource: only?.id ?? null,
      details,
      agent,
      problems,
    }
  }
  return {
    text: 'Some of this agent’s tools aren’t available to you',
    link: agent ? { label: 'Details', href: `/agents?open=${encodeURIComponent(agent)}` } : null,
    connectSource: null,
    details,
    agent,
    problems,
  }
}

const Dismissed = z.array(z.object({ agent: z.string(), problems: z.array(z.string()) }))
type DismissedEntry = z.infer<typeof Dismissed>[number]

const readDismissed = (): DismissedEntry[] => {
  try {
    const parsed = Dismissed.safeParse(JSON.parse(localStorage.getItem(DISMISSED_KEY) ?? '[]'))
    return parsed.success ? parsed.data : []
  } catch {
    return []
  }
}

export const isToolsNoteDismissed = (summary: Pick<ToolsSummary, 'agent' | 'problems'>) =>
  summary.agent !== '' &&
  readDismissed().some(
    (entry) =>
      entry.agent === summary.agent && summary.problems.every((p) => entry.problems.includes(p)),
  )

export const rememberToolsNoteDismissed = (summary: Pick<ToolsSummary, 'agent' | 'problems'>) => {
  try {
    const next = [
      ...readDismissed().filter(
        (entry) =>
          entry.agent !== summary.agent ||
          !entry.problems.every((p) => summary.problems.includes(p)),
      ),
      { agent: summary.agent, problems: summary.problems },
    ].slice(-DISMISSED_MAX)
    localStorage.setItem(DISMISSED_KEY, JSON.stringify(next))
  } catch {
    return
  }
}

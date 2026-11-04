import { z } from 'zod'
import type { ToolsSnapshot } from './useChatSession'
import { pluralWord, pluralize } from '../../patterns/pluralize'

const CONNECTIONS_HREF = '/settings/connections'
const DISMISSED_KEY = 'agnes-chat-tools-note-dismissed'
const DISMISSED_MAX = 200

export interface ToolsSummary {
  text: string
  link: { label: string; href: string } | null
  details: string
}

const toolLines = (snapshot: ToolsSnapshot): string[] => {
  const label = snapshot.tools_label || 'Passthrough tools, checked at run start'
  if (snapshot.tools_check === 'failed') {
    return [`${label}: the check failed, so which of this agent's tools work is unknown.`]
  }
  const hidden = snapshot.tools_hidden_unavailable ?? 0
  return [
    `${label}:`,
    ...(snapshot.tools_unavailable ?? []).map(
      (t) =>
        `Not available: ${t.name || 'a tool'} (${t.source_name || 'a connection you cannot see'}) - ${t.detail || t.reason || ''}`,
    ),
    ...(snapshot.tools_limited ?? []).map(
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

export const toolsSummary = (
  snapshot: ToolsSnapshot | null,
  isDefaultAgent: boolean,
): ToolsSummary | null => {
  if (!snapshot?.tools_check) return null
  const details = toolLines(snapshot).join('; ')
  if (snapshot.tools_check === 'failed') {
    return { text: 'Tool availability could not be checked', link: null, details }
  }
  const unavailable = snapshot.tools_unavailable ?? []
  const limited = snapshot.tools_limited ?? []
  const hidden = snapshot.tools_hidden_unavailable ?? 0
  if (unavailable.length === 0 && limited.length === 0 && hidden === 0) return null
  const problems = [
    ...unavailable.map((t) => ({ code: t.reason, source: t.source_id })),
    ...limited.map((t) => ({ code: t.code, source: t.source_id })),
  ]
  if (hidden === 0 && problems.every((p) => p.code === 'credential_missing')) {
    const count = new Set(problems.map((p, i) => p.source ?? `unidentified-${i}`)).size
    return {
      text: `${pluralize(count, 'connection')} not connected – some tools are unavailable`,
      link: { label: 'Connect', href: CONNECTIONS_HREF },
      details,
    }
  }
  const agentId = snapshot.agent_id
  return {
    text: 'Some tools are unavailable in this chat',
    link: {
      label: 'Details',
      href:
        agentId && !isDefaultAgent
          ? `/agents?open=${encodeURIComponent(agentId)}`
          : CONNECTIONS_HREF,
    },
    details,
  }
}

const readDismissed = (): string[] => {
  try {
    const parsed = z
      .array(z.string())
      .safeParse(JSON.parse(localStorage.getItem(DISMISSED_KEY) ?? '[]'))
    return parsed.success ? parsed.data : []
  } catch {
    return []
  }
}

export const isToolsNoteDismissed = (chatId: string) => readDismissed().includes(chatId)

export const rememberToolsNoteDismissed = (chatId: string) => {
  try {
    const next = [...readDismissed().filter((id) => id !== chatId), chatId].slice(-DISMISSED_MAX)
    localStorage.setItem(DISMISSED_KEY, JSON.stringify(next))
  } catch {
    return
  }
}

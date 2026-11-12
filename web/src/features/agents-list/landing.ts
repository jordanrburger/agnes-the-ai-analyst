import { agentStatus, needsYou, type AgentIndexRow, type AgentView } from './model'

const LAST_OPEN_KEY = 'agnes.agents.last-open'

function readAll(): Record<string, string> {
  try {
    const raw = localStorage.getItem(LAST_OPEN_KEY)
    const parsed: unknown = raw ? JSON.parse(raw) : null
    return parsed && typeof parsed === 'object' ? (parsed as Record<string, string>) : {}
  } catch {
    return {}
  }
}

export function readLastOpen(userId: string): string | null {
  const id = readAll()[userId]
  return typeof id === 'string' && id ? id : null
}

export function rememberLastOpen(userId: string, agentId: string) {
  try {
    const all = readAll()
    if (all[userId] === agentId) return
    localStorage.setItem(LAST_OPEN_KEY, JSON.stringify({ ...all, [userId]: agentId }))
  } catch {
    return
  }
}

export function landingAgent(
  view: AgentView,
  shown: readonly AgentIndexRow[],
  lastOpen: string | null,
): AgentIndexRow | null {
  if (view === 'templates') return null
  const available = shown.filter((a) => agentStatus(a).key !== 'paused')
  const pool = available.length > 0 ? available : shown
  const first = pool[0] ?? null
  if (view === 'needs_you' || view === 'scheduled') return first
  const last = lastOpen ? (pool.find((a) => a.id === lastOpen) ?? null) : null
  return pool.find(needsYou) ?? last ?? first
}

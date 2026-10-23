import type { AskSuggestion } from '../../patterns/AskBar'
import type { AgentResult, Suggestion } from './api'
import {
  dayOrder,
  isResumableChat,
  personalSuggestions,
  type DaySignals,
  type LastChat,
} from './model'

declare global {
  interface Window {
    agnesSessionsSeen?: { at: number; promise: Promise<unknown> } | null
  }
}

export const PROMPTS_SHOWN = 3

const RAIL_WAIT_MS = 800

export const RECENT_CHATS_KEY = ['home-dashboard', 'recent-chats'] as const

export async function recentChats(): Promise<LastChat[]> {
  if (!window.agnesSessionsSeen) await new Promise((done) => setTimeout(done, RAIL_WAIT_MS))
  const seen = window.agnesSessionsSeen
  if (!seen) return []
  const list = await seen.promise.catch(() => null)
  if (!Array.isArray(list)) return []
  return (list as LastChat[]).filter(isResumableChat)
}

export const NEWCOMER_STARTERS: AskSuggestion[] = [
  {
    id: 'newcomer-what-can-you-do',
    label: 'What can you help me with here?',
    reason: 'A good first question',
    tone: 'neutral',
  },
  {
    id: 'newcomer-what-data',
    label: 'What data can I ask you about?',
    reason: 'See what Agnes can reach for you',
    tone: 'neutral',
  },
]

export function isNewcomer({
  results,
  chats,
}: {
  results: AgentResult[]
  chats: LastChat[]
}): boolean {
  return results.length === 0 && chats.length < 3
}

export function pickStarters({
  results,
  chats,
  day,
  generic,
  now = new Date(),
}: {
  results: AgentResult[]
  chats: LastChat[]
  day?: DaySignals
  generic: Suggestion[]
  now?: Date
}): AskSuggestion[] {
  const personal: AskSuggestion[] = personalSuggestions({ results, chats, day, now })
  const gentle = isNewcomer({ results, chats }) ? NEWCOMER_STARTERS : []
  const fallback: AskSuggestion[] = dayOrder(generic, now).map((item) => ({
    id: item.id,
    label: item.label,
    reason: item.description || 'Suggested',
    tone: 'neutral',
  }))
  const seen = new Set<string>()
  return [...personal, ...gentle, ...fallback]
    .filter((item) => {
      const key = item.label.trim().toLowerCase()
      if (seen.has(key)) return false
      seen.add(key)
      return true
    })
    .slice(0, PROMPTS_SHOWN)
}

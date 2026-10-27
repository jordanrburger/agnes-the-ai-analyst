import type { AskSuggestion } from '../../patterns/AskBar'
import type { ChatAbout } from '../../patterns/askHandoff'
import type { AgentResult, HomePin, Suggestion } from './api'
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

export type Starter = AskSuggestion & { about?: ChatAbout }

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
  pins,
  results,
  chats,
}: {
  pins: HomePin[]
  results: AgentResult[]
  chats: LastChat[]
}): boolean {
  return pins.length === 0 && results.length === 0 && chats.length < 3
}

export function pickStarters({
  pins,
  results,
  chats,
  day,
  generic,
  now = new Date(),
}: {
  pins: HomePin[]
  results: AgentResult[]
  chats: LastChat[]
  day?: DaySignals
  generic: Suggestion[]
  now?: Date
}): Starter[] {
  const personal: Starter[] = personalSuggestions({ pins, results, chats, day, now })
  const gentle = isNewcomer({ pins, results, chats }) ? NEWCOMER_STARTERS : []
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

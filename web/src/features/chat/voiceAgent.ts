import type { PickerAgent } from './api'
import { postKey } from './agentChoices'

export interface CallTarget {
  slug: string
  name: string
}

export const callTarget = (
  agent: PickerAgent | undefined,
  bound: boolean,
  available: boolean,
): CallTarget | null => {
  if (bound || !available || !agent || !agent.voice_enabled) return null
  const slug = postKey(agent)
  if (!slug) return null
  return { slug, name: agent.name || 'Untitled agent' }
}

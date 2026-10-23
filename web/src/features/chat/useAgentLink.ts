import { useEffect, useRef } from 'react'
import type { PickerAgent } from './api'

export type AgentLinkOutcome =
  | { kind: 'open'; href: string }
  | { kind: 'pick'; id: string | null; key: string | null }
  | { kind: 'none' }

export const agentLinkOutcome = (
  ref: string,
  agents: readonly PickerAgent[] | undefined,
): AgentLinkOutcome => {
  const named = agents?.find((a) => a.id === ref) ?? agents?.find((a) => a.slug === ref)
  if (!named) return { kind: 'pick', id: null, key: ref }
  if (named.is_default === true) return { kind: 'none' }
  return { kind: 'open', href: `/agents?open=${encodeURIComponent(ref)}` }
}

export interface AgentLinkOptions {
  agentRef: string | null
  settled: boolean
  agents: readonly PickerAgent[] | undefined
  pick: (id: string | null, key: string | null) => void
  clear: () => void
}

export const useAgentLink = ({ agentRef, settled, agents, pick, clear }: AgentLinkOptions) => {
  const done = useRef(false)
  useEffect(() => {
    if (!agentRef || !settled || done.current) return
    done.current = true
    clear()
    const outcome = agentLinkOutcome(agentRef, agents)
    if (outcome.kind === 'open') window.location.assign(outcome.href)
    else if (outcome.kind === 'pick') pick(outcome.id, outcome.key)
  }, [agentRef, settled, agents, pick, clear])
}

import { useEffect, useRef } from 'react'
import { toast } from '../../patterns/toast'
import { errorCode, errorStatus, type chatApi, type PickerAgent } from './api'

export type AgentLinkOutcome =
  | { kind: 'main' }
  | { kind: 'open'; href: string }
  | { kind: 'pick'; id: string | null; key: string | null }
  | { kind: 'none' }

export const agentLinkOutcome = (
  ref: string,
  agents: readonly PickerAgent[] | undefined,
  conversations = false,
  question = '',
): AgentLinkOutcome => {
  if (conversations) return { kind: 'main' }
  const named = agents?.find((a) => a.id === ref) ?? agents?.find((a) => a.slug === ref)
  if (!named) return { kind: 'pick', id: null, key: ref }
  if (named.is_default === true) return { kind: 'none' }
  const ask = question ? `&ask=${encodeURIComponent(question)}` : ''
  return { kind: 'open', href: `/agents?open=${encodeURIComponent(ref)}${ask}` }
}

export interface MainConversationClient {
  rail: () => Promise<readonly { session_id: string; agent_id: string; agent_slug: string }[]>
  agents: () => Promise<readonly PickerAgent[]>
  ensureMainConversation: (ref: string) => Promise<{ session_id: string }>
}

export const findMainConversation = async (
  client: Omit<MainConversationClient, 'ensureMainConversation'>,
  ref: string,
  agents?: readonly PickerAgent[],
): Promise<string | null> => {
  const rows = await client.rail()
  const direct = rows.find((row) => row.agent_id === ref)
  if (direct) return direct.session_id
  if (!rows.some((row) => row.agent_slug === ref)) return null
  const known = agents ?? (await client.agents())
  const agent =
    known.find((a) => a.id === ref) ?? known.find((a) => a.mine === true && a.slug === ref)
  if (!agent) return null
  return rows.find((row) => row.agent_id === agent.id)?.session_id ?? null
}

export const openMainConversation = async (
  client: MainConversationClient,
  ref: string,
): Promise<string | null> => {
  try {
    return (
      (await findMainConversation(client, ref)) ??
      (await client.ensureMainConversation(ref)).session_id
    )
  } catch (error) {
    if (errorStatus(error) === 409 && errorCode(error) === 'agent_conversations_disabled') {
      return null
    }
    throw error
  }
}

export const MAIN_CONVERSATION_FAILED_COPY = "Couldn't open the conversation with this agent."

export interface AgentLinkOptions {
  agentRef: string | null
  question: string | undefined
  settled: boolean
  agents: readonly PickerAgent[] | undefined
  conversations: boolean
  client: ReturnType<typeof chatApi>
  pick: (id: string | null, key: string | null) => void
  clear: () => void
  open: (sessionId: string) => void
  seedHere: (question: string) => void
  seedIn: (sessionId: string, question: string) => void
}

export const useAgentLink = ({
  agentRef,
  question,
  settled,
  agents,
  conversations,
  client,
  pick,
  clear,
  open,
  seedHere,
  seedIn,
}: AgentLinkOptions) => {
  const done = useRef(false)
  useEffect(() => {
    if (!agentRef || done.current) return
    if (!settled) return
    done.current = true
    const fallback = () => {
      const outcome = agentLinkOutcome(agentRef, agents, false, question)
      if (outcome.kind === 'open') {
        window.location.assign(outcome.href)
        return
      }
      if (outcome.kind === 'pick') pick(outcome.id, outcome.key)
      if (question) seedHere(question)
    }
    const named = agents?.find((a) => a.id === agentRef) ?? agents?.find((a) => a.slug === agentRef)
    if (!conversations || named?.is_default === true) {
      clear()
      fallback()
      return
    }
    openMainConversation(client, agentRef).then(
      (sessionId) => {
        if (sessionId) {
          if (question) seedIn(sessionId, question)
          open(sessionId)
        } else {
          clear()
          pick(null, agentRef)
          if (question) seedHere(question)
        }
      },
      () => {
        clear()
        if (question) seedHere(question)
        toast.error(MAIN_CONVERSATION_FAILED_COPY)
      },
    )
  }, [
    agentRef,
    question,
    settled,
    agents,
    conversations,
    client,
    pick,
    clear,
    open,
    seedHere,
    seedIn,
  ])
}

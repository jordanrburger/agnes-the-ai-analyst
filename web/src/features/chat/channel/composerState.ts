import type { Channel } from '../../channels/api'
import { agentNameOf, reasonText } from './channelCopy'

export interface AskState {
  allowed: boolean
  reason: string
}

export const askStateOf = (
  channel: Channel,
  turnRunning: boolean,
  threadClosed: boolean,
): AskState => {
  if (turnRunning) return { allowed: false, reason: 'The agent is answering in this team topic.' }
  if (threadClosed) return { allowed: false, reason: 'This team topic is done.' }
  if (channel.can_ask_agent === false) {
    const code = channel.ask_agent_refusal ?? undefined
    if (code === 'channel_scope_not_shared') {
      return {
        allowed: false,
        reason: "The agent is paused: a member lost access to part of this channel's data.",
      }
    }
    if (code === 'channel_sealed') {
      return {
        allowed: false,
        reason: "The agent is paused: a restriction was added to the channel's data.",
      }
    }
    return { allowed: false, reason: reasonText(code, 'You cannot ask the agent right now.') }
  }
  return { allowed: true, reason: '' }
}

export const placeholderOf = (archived: boolean, closed: boolean): string => {
  if (archived) return 'This channel is archived.'
  if (closed) return 'This team topic is done. Reopen it to post.'
  return 'Write a message'
}

export const helpLineOf = (channel: Channel, ask: AskState): string => {
  if (!ask.allowed) return ask.reason
  return channel.agent_slug
    ? `Type @ to ask ${agentNameOf(channel)} or to mention a teammate.`
    : 'Type @ to mention a teammate.'
}

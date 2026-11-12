import { ApiError } from '../../../api/errors'
import type { Channel } from '../../channels/api'
import { channelErrorCode } from '../../channels/errors'
import type { ChannelMessage } from './channelApi'

const LOCKED = new Set([
  'channel_not_found',
  'thread_not_found',
  'not_a_member',
  'channel_scope_not_shared',
  'channel_sealed',
  'chat_access_denied',
  'chat_channels_disabled',
])

const REASONS: Record<string, string> = {
  channel_not_found: 'This channel does not exist, or you are not a member of it.',
  thread_not_found: 'This team topic does not exist, or you can no longer open it.',
  not_a_member: 'You are not a member of this channel.',
  channel_scope_not_shared:
    "A member lost access to part of this channel's data, and so did you, so it is closed to you until that is fixed.",
  channel_sealed:
    'A restriction was added to data this channel uses, so its history is hidden from everyone.',
  chat_access_denied: 'You no longer have chat access.',
  chat_channels_disabled: 'Channels are switched off on this instance.',
  channel_archived: 'This channel is archived and read-only.',
  channel_agent_unavailable: 'The agent of this channel is not available.',
  agent_not_allowed_in_channels: "The agent's owner does not allow it in channels.",
  mention_requires_agent_access:
    'Only people who may run this agent can ask it. Ask its owner for access.',
  turn_running: 'The agent is answering in this team topic. Mark it done when it has finished.',
  thread_limit_reached:
    'This channel already has the most open team topics allowed. Mark one done first.',
}

const CODE_TEXT: Record<string, string> = {
  channel_scope_not_shared: 'a member lost access to part of the data',
  channel_sealed: 'a restriction was added to the data',
  lease_expired: 'it took too long',
  stopped: 'someone stopped it',
  member_removed: 'the person who asked left the channel',
  agent_not_allowed_in_channels: "the agent's owner withdrew permission",
  channel_archived: 'the channel was archived',
  channel_deleted: 'the channel was deleted',
  context_epoch_changed: "the rules for the channel's data changed while it was working",
  channel_agent_unavailable: 'the agent became unavailable',
  mention_requires_agent_access: 'the person who asked may no longer run the agent',
  chat_access_denied: 'the person who asked lost chat access',
  chat_channels_disabled: 'channels were switched off',
}

const NOTE_TEXT: Record<string, string> = {
  answer_withheld: "The agent's answer was withheld",
  turn_failed: 'The agent could not finish its answer',
  turn_cancelled: "The agent's answer was cancelled",
  turn_refused: "The agent's answer was not published",
}

const POST_ERRORS: Record<string, string> = {
  channel_thread_busy:
    'The agent is answering another question in this team topic. Ask again when it has finished.',
  mention_requires_agent_access:
    'Only people who may run this agent can ask it. Ask its owner for access.',
  channel_scope_not_shared:
    "The agent is paused: a member lost access to part of this channel's data.",
  channel_sealed: "The agent is paused: a restriction was added to the channel's data.",
  agent_not_allowed_in_channels: "The agent's owner does not allow it in channels.",
  channel_agent_unavailable: 'The agent of this channel is not available.',
  channel_archived: 'This channel is archived and read-only.',
  thread_closed: 'This team topic is done. Reopen it to post.',
  concurrency_cap: 'You have too many agent runs going at once. Try again when one finishes.',
  chat_disabled: 'This server cannot run agents right now.',
  channel_engine_unsupported: "This instance's chat engine cannot run agents in channels.",
  channel_tools_unavailable: 'The tools agents use in channels are switched off on this instance.',
  message_too_long: 'That message is too long.',
  message_empty: 'Write a message first.',
}

export const LOAD_CHANNEL_FAILED = 'Could not load this channel. Try again.'
export const LOAD_TOPICS_FAILED = 'Could not load team topics. Try again.'
export const LOAD_DONE_TOPICS_FAILED = 'Could not load done team topics. Try again.'
export const LOAD_EARLIER_FAILED = 'Could not load earlier messages. Try again.'
export const START_TOPIC_FAILED = 'Could not start the team topic. Try again.'
export const RENAME_TOPIC_FAILED = 'Could not rename the team topic. Try again.'
export const CHANGE_TOPIC_FAILED = 'Could not change the team topic. Try again.'
export const STOP_FAILED = 'The agent could not be stopped. Try again.'
export const NO_TOPICS =
  'No team topics yet. Start one in the Team topics list to begin talking with your team.'
export const NO_DONE_TOPICS = 'No done team topics.'
export const NO_MENTION_MATCH = 'Nobody here matches.'

const GENERIC = 'Something went wrong. Try again.'

export const reasonText = (code: string | undefined, fallback?: string): string =>
  (code && REASONS[code]) || fallback || GENERIC

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null

const textOrNull = (value: unknown): string | null => (typeof value === 'string' ? value : null)

const toMessage = (raw: unknown): ChannelMessage | null => {
  if (!isRecord(raw)) return null
  const { id, thread_id, seq, author_kind, body, created_at } = raw
  if (
    typeof id !== 'string' ||
    typeof thread_id !== 'string' ||
    typeof seq !== 'number' ||
    typeof author_kind !== 'string' ||
    typeof body !== 'string' ||
    typeof created_at !== 'string'
  )
    return null
  return {
    id,
    thread_id,
    seq,
    author_kind,
    body,
    created_at,
    author_user_id: textOrNull(raw.author_user_id),
    author_name: textOrNull(raw.author_name),
    mentions_agent: raw.mentions_agent === true,
    turn_id: textOrNull(raw.turn_id),
  }
}

export const savedMessageOf = (error: unknown): ChannelMessage | null =>
  error instanceof ApiError && isRecord(error.detail) ? toMessage(error.detail.message) : null

export const lockCodeOf = (error: unknown): string | null => {
  const code = channelErrorCode(error)
  if (!code || !LOCKED.has(code)) return null
  return savedMessageOf(error) ? null : code
}

export const firstLockCode = (errors: readonly unknown[]): string | null => {
  for (const error of errors) {
    const code = lockCodeOf(error)
    if (code) return code
  }
  return null
}

export const failureText = (error: unknown, fallback: string): string =>
  reasonText(channelErrorCode(error), fallback)

export const postErrorText = (error: unknown, saved: boolean): string => {
  const code = channelErrorCode(error)
  const base = (code && POST_ERRORS[code]) || 'The message could not be sent. Try again.'
  return saved ? `Your message was posted. ${base}` : base
}

const MEMBER_NOTE_TEXT: Record<string, string> = {
  member_joined: 'joined the session',
  member_left: 'left the session',
  member_removed: 'was removed from the session',
}

export const systemText = (body: string, subjectName?: string | null): string => {
  const sep = body.indexOf(':')
  const kind = sep === -1 ? body : body.slice(0, sep)
  const code = sep === -1 ? '' : body.slice(sep + 1)
  if (kind === 'guard_rail_question') return 'A use of what you lend is waiting for your answer.'
  const memberNote = MEMBER_NOTE_TEXT[kind]
  if (memberNote) return `${subjectName || 'Someone'} ${memberNote}.`
  const lead = NOTE_TEXT[kind]
  if (!lead) return "The agent's answer was not published."
  const why = CODE_TEXT[code]
  return why ? `${lead}: ${why}.` : `${lead}.`
}

export type BannerTone = 'neutral' | 'warn' | 'danger'

export interface StatusBanner {
  tone: BannerTone
  text: string
}

export const isManager = (channel: Channel): boolean =>
  channel.role === 'owner' || channel.role === 'manager'

export const statusBannerOf = (channel: Channel): StatusBanner | null => {
  const manager = isManager(channel)
  if (channel.status === 'sealed') {
    const items = channel.sealed_items ?? []
    const base =
      'A restriction was added to data this channel uses. Its history is hidden from everyone and the agent is paused.'
    return {
      tone: 'danger',
      text: manager && items.length > 0 ? `${base} Restricted: ${items.join(', ')}.` : base,
    }
  }
  if (channel.status === 'blocked') {
    const base =
      "A member lost access to part of this channel's data, so the agent is paused for everyone."
    const problems = channel.problems ?? []
    if (!manager || problems.length === 0) return { tone: 'warn', text: base }
    const who = problems.map((p) => {
      const items = p.items ?? []
      return `${p.email || p.user_id}${items.length > 0 ? ` (${items.join(', ')})` : ''}`
    })
    return {
      tone: 'warn',
      text: `${base} Fix it by restoring access or removing: ${who.join('; ')}.`,
    }
  }
  if (channel.status === 'agent_unavailable') {
    return {
      tone: 'warn',
      text: reasonText(
        channel.ask_agent_refusal ?? undefined,
        'The agent of this channel is not available.',
      ),
    }
  }
  if (channel.status === 'archived') {
    return { tone: 'neutral', text: 'This channel is archived and read-only.' }
  }
  return null
}

export const agentNameOf = (channel: Channel): string =>
  channel.agent_name || channel.agent_slug || 'the agent'

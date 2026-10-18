import { ApiError } from '../../api/errors'

const ERROR_TEXT: Record<string, string> = {
  chat_channels_disabled: 'Channels are switched off on this instance.',
  channel_not_found: 'This channel does not exist, or you are not a member of it.',
  agent_not_found: 'That agent no longer exists, or you may no longer run it.',
  agent_not_allowed_in_channels: 'The agent’s owner does not allow it in channels.',
  channel_agent_unavailable: 'That agent is not available.',
  channel_role_required:
    'Only an owner or manager can do that, and only an owner can change roles.',
  channel_archived: 'This channel is archived and read-only.',
  channel_sealed: 'This channel is sealed: a restriction was added to the data it uses.',
  member_lacks_scope: 'That person cannot read all of the data this channel uses.',
  member_lacks_chat: 'That person does not have chat access.',
  user_not_found: 'No active person has that email address.',
  member_limit_reached: 'This channel already has the most members allowed.',
  member_not_found: 'That person is not a member of this channel.',
  last_owner: 'A channel needs at least one owner. Make someone else an owner first.',
  scope_item_restricted:
    'Some of that data has a row-level or per-document restriction and cannot be used.',
  scope_item_not_found: 'Some of that data no longer exists.',
  scope_too_large: 'That is more data than a channel can use. Pick fewer items.',
  scope_item_not_in_agent_authority: 'The agent cannot reach some of that data.',
  nothing_to_update: 'Change something first.',
}

const FALLBACK = 'Something went wrong. Try again.'

export function channelErrorCode(error: unknown): string | undefined {
  if (!(error instanceof ApiError)) return undefined
  const detail = error.detail
  return detail && typeof detail === 'object' && 'code' in detail ? String(detail.code) : undefined
}

export function channelErrorText(error: unknown): string {
  const code = channelErrorCode(error)
  const base = (code && ERROR_TEXT[code]) || FALLBACK
  if (error instanceof ApiError && code === 'member_lacks_scope') {
    const detail = error.detail as { items?: unknown }
    const items = Array.isArray(detail.items) ? detail.items.map(String) : []
    return items.length > 0 ? `${base} Missing: ${items.join(', ')}.` : base
  }
  return base
}

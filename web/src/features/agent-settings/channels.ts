import type { ApiClient } from '../../api/client'
import { ApiError, unwrap } from '../../api/errors'
import type { components } from '../../api/schema'
import { pluralWord } from '../../patterns/pluralize'

export type ChannelAllowance = components['schemas']['ChatChannelAllowAgentOut']

export function channelsApi(api: ApiClient) {
  const path = (agentId: string) => ({ path: { agent_slug: agentId } })
  return {
    get: (agentId: string): Promise<ChannelAllowance> =>
      unwrap(api.GET('/api/v1/agents/{agent_slug}/allow-in-channels', { params: path(agentId) })),
    set: (agentId: string, allowed: boolean): Promise<ChannelAllowance> =>
      unwrap(
        api.PUT('/api/v1/agents/{agent_slug}/allow-in-channels', {
          params: path(agentId),
          body: { allowed },
        }),
      ),
  }
}

const MESSAGES: Readonly<Record<string, string>> = {
  agent_owner_required: 'Only the agent’s owner can change this.',
  agent_not_found: 'This agent no longer exists.',
}

export const failureCode = (failure: unknown): string => {
  const detail = failure instanceof ApiError ? failure.detail : null
  return typeof detail === 'object' && detail !== null && 'code' in detail
    ? String(detail.code)
    : ''
}

export function channelsError(failure: unknown): string {
  if (failure instanceof ApiError && failure.status === 501)
    return 'This needs the Postgres app-state backend, which this instance does not run.'
  return MESSAGES[failureCode(failure)] ?? 'Something went wrong. Try again.'
}

export const channelsHidden = (failure: unknown): boolean =>
  failure instanceof ApiError && (failure.status === 404 || failure.status === 501)

const channelWord = (n: number) => pluralWord(n, 'channel')

export function channelsSummary(data: ChannelAllowance | null | undefined): string {
  if (data === undefined) return '…'
  if (data === null) return 'Unavailable'
  if (!data.allowed) return 'Off'
  const n = data.channel_count
  return n ? `On · ${n} ${channelWord(n)}` : 'On'
}

export function otherChannelsWords(data: ChannelAllowance): string | null {
  const mine = data.channels?.length ?? 0
  const others = data.channel_count - mine
  if (others > 0)
    return mine
      ? `And ${others} more ${channelWord(others)} you are not a member of.`
      : `It sits in ${others} ${channelWord(others)} you are not a member of.`
  return mine ? null : 'It is not in any channel yet.'
}

export const turnOffWarning = (count: number): string =>
  `Turning this off stops the agent in ${count} ${channelWord(count)} at once, and any answer it is working on is dropped. Continue?`

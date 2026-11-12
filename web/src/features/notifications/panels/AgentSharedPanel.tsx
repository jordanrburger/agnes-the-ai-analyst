import { useQuery } from '@tanstack/react-query'
import { useMemo, type ReactNode } from 'react'
import type { ApiClient } from '../../../api/client'
import { ApiError } from '../../../api/errors'
import { OutcomeView, Timestamp } from '../../../patterns'
import { AgentAvatar } from '../../../patterns/AgentAvatar'
import { agentsListApi } from '../../agents-list/api'
import type { AgentIndexRow } from '../../agents-list/model'
import { MANAGE_IN_ADMIN, ownerLeftText } from '../../agents-list/UnavailableAgentPane'
import type { NotificationItem } from '../api'
import { activityAt } from '../format'
import { PageLink } from '../PageLink'
import { agentHref, bodyParts } from './panelFor'

export interface AgentSharedPanelProps {
  api: ApiClient
  item: NotificationItem
  agentId: string
  agentProfiles: boolean
  now: Date
  onOpenPage: (item: NotificationItem, href: string) => void
  onMarkRead: (item: NotificationItem) => void
}

export const AGENT_GONE_TEXT = "This agent isn't available any more."

const INDEX_KEY = ['agents-index'] as const

export function sharedWithYou(body: string | null | undefined): {
  group: string | null
  actor: string | null
} {
  const { event, details } = bodyParts(body)
  const group = /^Shared with you via (.+)$/.exec(event)?.[1] ?? null
  const name = (details[0] ?? '').replace(/^added by /, '')
  const actor = name ? name.charAt(0).toUpperCase() + name.slice(1) : null
  return { group, actor }
}

type Availability =
  | { state: 'loading' }
  | { state: 'live' }
  | { state: 'owner_left'; agent: AgentIndexRow; isAdmin: boolean }
  | { state: 'gone' }
  | { state: 'unknown' }

function useAvailability(api: ApiClient, agentId: string, agentProfiles: boolean): Availability {
  const client = useMemo(() => agentsListApi(api), [api])
  const index = useQuery({
    queryKey: INDEX_KEY,
    queryFn: client.index,
    retry: false,
    enabled: agentProfiles,
  })
  if (!agentProfiles) return { state: 'gone' }
  if (index.isPending) return { state: 'loading' }
  if (index.isError) {
    const status = index.error instanceof ApiError ? index.error.status : 0
    return status === 403 || status === 404 ? { state: 'gone' } : { state: 'unknown' }
  }
  const agent = index.data.agents.find((a) => a.id === agentId)
  if (!agent) return { state: 'gone' }
  if (!agent.ownership.owner_active) {
    return { state: 'owner_left', agent, isAdmin: index.data.is_admin }
  }
  return { state: 'live' }
}

export function AgentSharedPanel({
  api,
  item,
  agentId,
  agentProfiles,
  now,
  onOpenPage,
  onMarkRead,
}: AgentSharedPanelProps) {
  const availability = useAvailability(api, agentId, agentProfiles)
  const { group, actor } = sharedWithYou(item.body)
  const title = actor
    ? `${actor} shared ${item.title} with you`
    : `${item.title} is shared with you`
  const unavailable = availability.state === 'owner_left' || availability.state === 'gone'
  const link = (href: string, label: string, primary: boolean) => (
    <PageLink
      item={item}
      href={href}
      primary={primary}
      onOpenPage={onOpenPage}
      onMarkRead={onMarkRead}
    >
      {label}
    </PageLink>
  )

  let description: ReactNode = (
    <>
      {group ? `You can use it as a member of ${group} · ` : null}
      <Timestamp value={activityAt(item)} now={now} />
    </>
  )
  let actions =
    availability.state === 'live' ? link(agentHref(agentId), 'Start a conversation', true) : null
  if (availability.state === 'owner_left') {
    description = ownerLeftText(availability.agent, availability.isAdmin)
    actions = availability.isAdmin ? link(MANAGE_IN_ADMIN.href, MANAGE_IN_ADMIN.label, false) : null
  }
  if (availability.state === 'gone') description = AGENT_GONE_TEXT
  if (availability.state === 'unknown')
    description = 'We couldn’t check this agent right now. Open the Agents page to try again.'

  return (
    <OutcomeView
      mark={
        unavailable ? (
          <AgentAvatar seed={agentId} kind="gone" size={64} state="idle" flat />
        ) : (
          <AgentAvatar seed={agentId} size={64} />
        )
      }
      title={title}
      description={description}
      actions={actions}
    />
  )
}

import { Badge, Button, ButtonInline, Card } from '@keboola/design'
import type { ReactNode } from 'react'
import { formatDay } from '../admin-agents/format'
import {
  firstName,
  groupLabel,
  ownerLabel,
  type PendingActions,
} from '../admin-agents/PendingBlock'
import type { AdminAgentPendingShare, AdminAgentRow } from '../admin-agents/types'

/** One waiting share request, with the agent it is about. */
export interface ShareRequest {
  row: AdminAgentRow
  request: AdminAgentPendingShare
}

/** Every waiting request across the inventory, longest-waiting first. */
export function shareRequestsOldestFirst(rows: readonly AdminAgentRow[]): ShareRequest[] {
  return rows
    .flatMap((row) => row.pending_shares.map((request) => ({ row, request })))
    .sort((a, b) => (a.request.created_at ?? '').localeCompare(b.request.created_at ?? ''))
}

/** “12 people” — what an approval reaches. Empty when it could not be counted. */
export function peopleText(request: AdminAgentPendingShare): string {
  const n = request.member_count
  if (n === null || n === undefined) return ''
  const people = `${n} ${n === 1 ? 'person' : 'people'}`
  return request.is_everyone ? `Everyone on the instance (${people})` : people
}

/** One line on what the agent can reach, in the owner's terms. */
export function reachLine(row: AdminAgentRow): string {
  const { reach } = row
  if (reach.kind === 'all') return `Everything ${firstName(row.owner_name)} can reach`
  const parts: string[] = []
  const counted = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`
  if (reach.knowledge_names.length > 0) parts.push(`Knowledge: ${reach.knowledge_names.join(', ')}`)
  else if (reach.knowledge > 0)
    parts.push(counted(reach.knowledge, 'knowledge source', 'knowledge sources'))
  if (reach.plugin_names.length > 0) parts.push(`Tools: ${reach.plugin_names.join(', ')}`)
  else if (reach.plugins > 0) parts.push(counted(reach.plugins, 'tool', 'tools'))
  return parts.length > 0 ? parts.join(' · ') : 'Nothing attached yet'
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="tw:flex tw:flex-col tw:gap-0.5">
      <dt className="tw:text-xs tw:text-muted-foreground">{label}</dt>
      <dd className="tw:m-0 tw:text-sm">{children}</dd>
    </div>
  )
}

/** Waiting requests grouped by agent, so an agent asked for several groups is
    one card; groups (and requests inside them) longest-waiting first. */
export interface AgentRequests {
  row: AdminAgentRow
  requests: AdminAgentPendingShare[]
}

export function requestsByAgent(items: readonly ShareRequest[]): AgentRequests[] {
  const groups = new Map<string, AgentRequests>()
  for (const { row, request } of items) {
    const g = groups.get(row.id) ?? { row, requests: [] }
    g.requests.push(request)
    groups.set(row.id, g)
  }
  return [...groups.values()]
}

function RequestRow({
  row,
  request,
  actions,
  highlighted,
}: {
  row: AdminAgentRow
  request: AdminAgentPendingShare
  actions: PendingActions
  highlighted: boolean
}) {
  const target = groupLabel(request)
  const asker = request.requested_by_owner
    ? ownerLabel(row)
    : request.requested_by_email || ownerLabel(row)
  const day = formatDay(request.created_at)
  const people = peopleText(request)
  return (
    <li
      id={`request-${request.request_id}`}
      data-testid="request-card"
      data-highlighted={highlighted ? 'true' : undefined}
      className={
        'tw:flex tw:flex-wrap tw:items-center tw:gap-x-4 tw:gap-y-2 tw:border-t tw:border-border tw:pt-3' +
        (highlighted ? ' tw:rounded-md tw:ring-2 tw:ring-primary tw:p-3' : '')
      }
    >
      <div className="tw:flex tw:min-w-0 tw:flex-1 tw:flex-col tw:gap-0.5">
        <span className="tw:text-sm tw:font-medium">Wants to share with {target}</span>
        <small className="tw:text-muted-foreground">
          {people ? `Would reach ${people} · ` : ''}
          Asked by {asker}
          {day ? ` · ${day}` : ''}
        </small>
      </div>
      <div className="tw:flex tw:flex-wrap tw:gap-2">
        <Button
          type="button"
          size="small"
          variant="outline"
          disabled={actions.busy}
          aria-label={`Decline sharing “${row.name}” with ${target}`}
          onClick={() => actions.onDecline(row, request)}
        >
          Decline
        </Button>
        <Button
          type="button"
          size="small"
          variant="primary"
          disabled={actions.busy}
          aria-label={`Approve sharing “${row.name}” with ${target}`}
          onClick={() => actions.onApprove(row, request)}
        >
          Approve
        </Button>
      </div>
    </li>
  )
}

export function RequestCard({
  group,
  actions,
  highlightedId,
  onOpen,
}: {
  group: AgentRequests
  actions: PendingActions
  highlightedId: string
  onOpen: (row: AdminAgentRow) => void
}) {
  const { row, requests } = group
  return (
    <Card bordered data-testid="request-group">
      <Card.Content className="tw:flex tw:flex-col tw:gap-3">
        <div className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
          <ButtonInline
            type="button"
            className="tw:font-semibold"
            aria-label={`Open “${row.name}”`}
            onClick={() => onOpen(row)}
          >
            {row.name}
          </ButtonInline>
          {row.status === 'ready' ? (
            <Badge variant="pill" color="green-inverse">
              Ready
            </Badge>
          ) : (
            <Badge variant="pill" color="gray-inverse">
              Draft
            </Badge>
          )}
        </div>
        <dl className="tw:m-0 tw:flex tw:flex-wrap tw:gap-x-4 tw:gap-y-2">
          <Fact label="Owner">{ownerLabel(row)}</Fact>
          <Fact label="What it can reach">{reachLine(row)}</Fact>
        </dl>
        <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-3 tw:p-0">
          {requests.map((request) => (
            <RequestRow
              key={request.request_id}
              row={row}
              request={request}
              actions={actions}
              highlighted={request.request_id === highlightedId}
            />
          ))}
        </ul>
      </Card.Content>
    </Card>
  )
}

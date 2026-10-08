import { Badge, ButtonInline } from '@keboola/design'
import type { UseQueryResult } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { FactList, SidePanel, StateView } from '../../patterns'
import { formatDateTime, formatDay } from './format'
import { PendingBlock, firstName, ownerLabel, type PendingActions } from './PendingBlock'
import type { AdminAgentRow, AdminAgentShare, AgentShareEvent, AgentShareHistory } from './types'

export function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="tw:flex tw:flex-col tw:gap-2">
      <h3 className="tw:m-0 tw:text-sm tw:font-semibold">{title}</h3>
      {children}
    </section>
  )
}

export function reachSummary(row: AdminAgentRow): ReactNode {
  const { reach } = row
  if (reach.kind === 'all') return `Everything ${firstName(row.owner_name)} can reach`
  const parts: string[] = []
  const counted = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`
  if (reach.knowledge_names.length > 0) parts.push(`Knowledge: ${reach.knowledge_names.join(', ')}`)
  else if (reach.knowledge > 0)
    parts.push(counted(reach.knowledge, 'knowledge source', 'knowledge sources'))
  if (reach.plugin_names.length > 0) parts.push(`Tools: ${reach.plugin_names.join(', ')}`)
  else if (reach.plugins > 0) parts.push(counted(reach.plugins, 'tool', 'tools'))
  if (parts.length === 0) {
    const anyAll = [
      reach.tables_mode,
      reach.plugins_mode,
      reach.connections_mode,
      reach.memory_mode,
    ].includes('all')
    // With an area open to everything the owner has, "reaches nothing" would be false.
    return anyAll ? 'Nothing attached.' : 'Nothing attached yet, so it reaches nothing.'
  }
  return (
    <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-1 tw:p-0">
      {parts.map((p) => (
        <li key={p}>{p}</li>
      ))}
    </ul>
  )
}

export function grantedHow(share: AdminAgentShare): string {
  if (share.source === 'share_request') return 'by approving a request'
  if (share.source === 'access_page' || share.source === 'admin') return 'on the Access page'
  return 'shared directly'
}

export function ShareLine({ share }: { share: AdminAgentShare }) {
  const day = formatDay(share.granted_at)
  const meta = [
    share.granted_by ? `Granted by ${share.granted_by}` : 'Granted',
    grantedHow(share),
    day,
  ]
    .filter(Boolean)
    .join(' · ')
  return (
    <li className="tw:flex tw:flex-col">
      <span className="tw:font-medium">{share.group || 'A group'}</span>
      <small className="tw:text-muted-foreground">{meta}</small>
    </li>
  )
}

function viaText(via: string | null | undefined): string {
  if (via === 'access_page') return 'on the Access page'
  if (via === 'group_deleted') return 'when the group was deleted'
  if (via === 'owner' || via === 'admin') return 'from Share'
  return ''
}

function eventSentence(e: AgentShareEvent, ownerName: string): string {
  const group = e.is_everyone ? 'Everyone' : e.group
  const actor =
    e.actor || (e.kind === 'requested' || e.kind === 'withdrawn' ? ownerName : 'Someone')
  switch (e.kind) {
    case 'requested':
      return `${actor} asked to share with ${group}`
    case 'added':
      return `${actor} added ${group}`
    case 'approved':
      return `${actor} approved sharing with ${group}`
    case 'declined':
      return `${actor} declined sharing with ${group}`
    case 'withdrawn':
      return `${actor} withdrew the request for ${group}`
    case 'removed':
      return e.actor ? `${e.actor} removed ${group}` : `${group} was removed`
  }
}

function HistoryItem({ event, ownerName }: { event: AgentShareEvent; ownerName: string }) {
  const meta = [viaText(event.via), formatDateTime(event.at)].filter(Boolean).join(' · ')
  // Only a reason somebody typed is a quote; a system note for an Access-page
  // change is metadata.
  const quote = event.note && event.via !== 'access_page' && event.via !== 'group_deleted'
  return (
    <li className="tw:flex tw:flex-col tw:gap-1 tw:border-l tw:border-border tw:pl-3">
      <span>
        {eventSentence(event, ownerName)}
        {event.pending && (
          <>
            {' '}
            <Badge variant="pill" color="orange-inverse">
              Waiting
            </Badge>
          </>
        )}
      </span>
      {quote && (
        <blockquote className="tw:m-0 tw:border-l tw:border-border tw:pl-2 tw:text-muted-foreground">
          “{event.note}”
        </blockquote>
      )}
      {meta && <small className="tw:text-muted-foreground">{meta}</small>}
    </li>
  )
}

export function History({
  query,
  ownerName,
}: {
  query: UseQueryResult<AgentShareHistory>
  ownerName: string
}) {
  if (query.isPending) return <StateView state="loading" message="Loading history…" />
  if (query.isError)
    return (
      <StateView state="failed" message={`Could not load the history: ${query.error.message}`} />
    )
  const { events } = query.data
  if (events.length === 0)
    return (
      <StateView
        state="empty"
        message="Nothing yet. Requests, decisions and changes will show here."
      />
    )
  return (
    <ol className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-3 tw:p-0">
      {events.map((e, i) => (
        <HistoryItem
          key={`${e.request_id ?? 'x'}-${e.kind}-${e.at ?? i}-${i}`}
          event={e}
          ownerName={ownerName}
        />
      ))}
    </ol>
  )
}

export interface AgentPanelProps {
  row: AdminAgentRow | null
  history: UseQueryResult<AgentShareHistory>
  pending: PendingActions
  onClose: () => void
  /** Decision dialogs: rendered inside the panel so they stack above it. */
  dialogs: ReactNode
}

export function AgentPanel({ row, history, pending, onClose, dialogs }: AgentPanelProps) {
  const owner = row ? ownerLabel(row) : ''
  return (
    <SidePanel
      open={row !== null}
      onOpenChange={(open) => !open && onClose()}
      title={row?.name ?? ''}
      subtitle={
        row ? `Owned by ${owner} · ${row.status === 'ready' ? 'Ready' : 'Draft'}` : undefined
      }
      footer={
        <ButtonInline asChild variant="link">
          <a href="/admin/access">Change who can use it on Access</a>
        </ButtonInline>
      }
    >
      {row && (
        <div className="tw:flex tw:flex-col tw:gap-6 tw:py-4">
          <FactList facts={[{ label: 'Role', value: row.role || 'No role yet' }]} />
          <Section title="What it can reach">
            <div>{reachSummary(row)}</div>
          </Section>
          {row.pending_shares.length > 0 && (
            <Section title="Waiting for approval">
              <div className="tw:flex tw:flex-col tw:gap-2">
                {row.pending_shares.map((request) => (
                  <PendingBlock
                    key={request.request_id}
                    row={row}
                    request={request}
                    actions={pending}
                  />
                ))}
              </div>
            </Section>
          )}
          <Section title="Who can use it">
            {!row.shares_known ? (
              <small>Could not be read.</small>
            ) : row.shares.length === 0 ? (
              <small>Only {firstName(row.owner_name)} for now.</small>
            ) : (
              <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-2 tw:p-0">
                {row.shares.map((s) => (
                  <ShareLine key={`${s.group_id ?? s.group}`} share={s} />
                ))}
              </ul>
            )}
          </Section>
          <Section title="History">
            <History query={history} ownerName={firstName(row.owner_name)} />
          </Section>
        </div>
      )}
      {dialogs}
    </SidePanel>
  )
}

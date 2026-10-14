import { Badge, ButtonInline } from '@keboola/design'
import type { UseQueryResult } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import { FactList, SidePanel, StateView, Timestamp } from '../../patterns'
import { PendingBlock, firstName, ownerLabel } from './PendingBlock'
import type { AdminAgentRow, AdminAgentShare, AgentShareEvent, AgentShareHistory } from './types'

export function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="tw:flex tw:flex-col tw:gap-2">
      <h3 className="tw:m-0 tw:text-sm tw:font-semibold">{title}</h3>
      {children}
    </section>
  )
}

const OPEN_AREAS = [
  ['tables_mode', 'data'],
  ['plugins_mode', 'skills'],
  ['connections_mode', 'connections'],
  ['memory_mode', 'memory'],
] as const

export function reachSummary(row: AdminAgentRow): ReactNode {
  const { reach } = row
  const owner = firstName(row.owner_name)
  if (reach.kind === 'all') return `Everything ${owner} can reach`
  const open = OPEN_AREAS.filter(([field]) => reach[field] === 'all').map(([, label]) => label)
  const parts: string[] = []
  const counted = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`
  const lead = open.length > 0 ? 'Also attached' : null
  if (reach.knowledge_names.length > 0)
    parts.push(`${lead ?? 'Knowledge'}: ${reach.knowledge_names.join(', ')}`)
  else if (reach.knowledge > 0)
    parts.push(counted(reach.knowledge, 'knowledge source', 'knowledge sources'))
  if (reach.plugin_names.length > 0)
    parts.push(`${lead ?? 'Skills and connections'}: ${reach.plugin_names.join(', ')}`)
  else if (reach.plugins > 0)
    parts.push(counted(reach.plugins, 'skill or connection', 'skills and connections'))
  const everything =
    open.length > 0
      ? `All of ${owner}’s ${open.length < 2 ? open.join('') : `${open.slice(0, -1).join(', ')} and ${open[open.length - 1]}`}`
      : null
  if (everything) parts.unshift(everything)
  if (parts.length === 0) return 'Nothing attached yet, so it reaches nothing.'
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
  const meta = [share.granted_by ? `Granted by ${share.granted_by}` : 'Granted', grantedHow(share)]
    .filter(Boolean)
    .join(' · ')
  return (
    <li className="tw:flex tw:flex-col">
      <span className="tw:font-medium">{share.group || 'A group'}</span>
      <small className="tw:text-muted-foreground">
        {meta}
        {share.granted_at && (
          <>
            {' · '}
            <Timestamp value={share.granted_at} />
          </>
        )}
      </small>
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
  const via = viaText(event.via)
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
      {(via || event.at) && (
        <small className="tw:text-muted-foreground">
          {via}
          {via && event.at && ' · '}
          {event.at && <Timestamp value={event.at} />}
        </small>
      )}
    </li>
  )
}

export function History({
  query,
  ownerName,
  exclude,
}: {
  query: UseQueryResult<AgentShareHistory>
  ownerName: string
  exclude?: (event: AgentShareEvent) => boolean
}) {
  if (query.isPending) return <StateView state="loading" message="Loading history…" />
  if (query.isError)
    return (
      <StateView state="failed" message={`Could not load the history: ${query.error.message}`} />
    )
  // Oldest first, so it reads as a story; an ask sorts before its decision when they tie.
  const rank = (e: AgentShareEvent) => (e.kind === 'requested' ? 0 : 1)
  const events = query.data.events
    .filter((e) => !exclude?.(e))
    .sort((a, b) => (a.at ?? '').localeCompare(b.at ?? '') || rank(a) - rank(b))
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
  onClose: () => void
}

export function AgentPanel({ row, history, onClose }: AgentPanelProps) {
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
                  <PendingBlock key={request.request_id} row={row} request={request} />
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
    </SidePanel>
  )
}

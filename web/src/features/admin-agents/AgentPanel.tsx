import { ButtonInline } from '@keboola/design'
import type { UseQueryResult } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import {
  AppLink,
  FactList,
  KindGlyph,
  ResourceChip,
  ResourceGroup,
  SidePanel,
  StatusMark,
  LoadFailed,
  StateView,
  Timestamp,
  type ResourceKind,
} from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { glassEnabled } from '../../patterns/glass/glassLooks'
import { adminAvatarState } from './avatarState'
import { SHARING_FIELD, SHARING_PENDING } from '../../patterns/sharing'
import type { KindGlyphName } from '../../patterns/KindGlyph'
import { actsAsWords, reachLine, reachWords, type ReachAccess } from '../agents-list/reachWords'
import { adminAgentStatus, agentName } from './columns'
import { PendingBlock, ownerLabel, ownerShortName } from './PendingBlock'
import type { AdminAgentRow, AdminAgentShare, AgentShareEvent, AgentShareHistory } from './types'
import { pluralize } from '../../patterns/pluralize'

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
  const owner = ownerShortName(row)
  if (reach.kind === 'all') return `Everything ${owner} can reach`
  const open = OPEN_AREAS.filter(([field]) => reach[field] === 'all').map(([, label]) => label)
  const parts: string[] = []
  const lead = open.length > 0 ? 'Also attached' : null
  if (reach.knowledge_names.length > 0)
    parts.push(`${lead ?? 'Knowledge'}: ${reach.knowledge_names.join(', ')}`)
  else if (reach.knowledge > 0)
    parts.push(pluralize(reach.knowledge, 'knowledge source', 'knowledge sources'))
  if (reach.plugin_names.length > 0)
    parts.push(`${lead ?? 'Skills and connections'}: ${reach.plugin_names.join(', ')}`)
  else if (reach.plugins > 0)
    parts.push(pluralize(reach.plugins, 'skill or connection', 'skills and connections'))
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

type ReachItemType = AdminAgentRow['reach']['items'][number]['type']

const REACH_GROUPS: {
  type: ReachItemType
  label: string
  area: string
  kind: ResourceKind
  glyph: KindGlyphName
  mode?: 'tables_mode' | 'plugins_mode' | 'connections_mode' | 'memory_mode'
}[] = [
  {
    type: 'data_package',
    label: 'Data packages',
    area: 'Data',
    kind: 'data',
    glyph: 'data',
    mode: 'tables_mode',
  },
  { type: 'collection', label: 'Files', area: 'Files', kind: 'collection', glyph: 'collection' },
  {
    type: 'skill',
    label: 'Skills',
    area: 'Skills',
    kind: 'skill',
    glyph: 'skill',
    mode: 'plugins_mode',
  },
  {
    type: 'connection',
    label: 'Connections',
    area: 'Connections',
    kind: 'connection',
    glyph: 'connection',
    mode: 'connections_mode',
  },
  {
    type: 'memory_domain',
    label: 'Memory',
    area: 'Memory',
    kind: 'memory',
    glyph: 'memory',
    mode: 'memory_mode',
  },
]

export function ReachGroups({ row }: { row: AdminAgentRow }) {
  const { reach } = row
  const owner = ownerShortName(row)
  if (reach.kind === 'all') return <p className="tw:m-0">Everything {owner} can reach</p>
  const items = reach.items ?? []
  const groups = REACH_GROUPS.map((g) => {
    const mine = items.filter((i) => i.type === g.type)
    const open = g.mode ? reach[g.mode] === 'all' : false
    const access: ReachAccess =
      g.type === 'connection' && !mine.some((i) => i.acts_as_owner) ? 'viewer' : 'owner'
    return { ...g, open, items: mine, lead: reachWords(access, owner, open) }
  }).filter((g) => g.open || g.items.length > 0)
  if (groups.length === 0) return <>{reachSummary(row)}</>
  const sections = groups
    .reduce<{ lead: string; groups: typeof groups }[]>((acc, g) => {
      const same = acc.find((x) => x.lead === g.lead)
      if (same) same.groups.push(g)
      else acc.push({ lead: g.lead, groups: [g] })
      return acc
    }, [])
    .map((x) => ({
      ...x,
      line: reachLine(
        x.groups.map((g) => g.area),
        x.lead,
      ),
    }))
  const actsAs = items.find((i) => i.type === 'connection' && i.acts_as_owner)
  return (
    <div className="tw:flex tw:flex-col tw:gap-3">
      {sections.map((section) => (
        <div key={section.lead} className="tw:flex tw:flex-col tw:gap-2">
          <small className="tw:text-muted-foreground">{section.line}</small>
          {section.groups.map((g) => (
            <ResourceGroup key={g.type} label={g.label} icon={<KindGlyph kind={g.glyph} />}>
              {g.open ? <ResourceChip kind={g.kind} name={`All ${owner} can reach`} /> : null}
              {g.items.map((item, i) => (
                <ResourceChip
                  key={`${item.name}-${i}`}
                  kind={g.kind}
                  name={item.name}
                  actsAs={item.acts_as_owner ? owner : undefined}
                />
              ))}
            </ResourceGroup>
          ))}
        </div>
      ))}
      {actsAs ? (
        <small className="tw:text-muted-foreground">{actsAsWords(actsAs.name, owner)}</small>
      ) : null}
    </div>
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
      return e.via === 'covered_by_everyone'
        ? `The request for ${group} closed because Everyone already has access`
        : `${actor} withdrew the request for ${group}`
    case 'removed':
      return e.actor ? `${e.actor} removed ${group}` : `${group} was removed`
  }
}

function HistoryItem({ event, ownerName }: { event: AgentShareEvent; ownerName: string }) {
  const via = viaText(event.via)
  // Only a reason somebody typed is a quote; a system note for an Access-page
  // change is metadata.
  const quote =
    event.note &&
    event.via !== 'access_page' &&
    event.via !== 'group_deleted' &&
    event.via !== 'covered_by_everyone'
  return (
    <li className="tw:flex tw:flex-col tw:gap-1 tw:border-l tw:border-border tw:pl-3">
      <span>
        {eventSentence(event, ownerName)}
        {event.pending && (
          <>
            {' '}
            <StatusMark tone="needs-you" label={SHARING_PENDING} />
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
  if (query.isError) return <LoadFailed what="the history" query={query} />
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
  brand: string
  history: UseQueryResult<AgentShareHistory>
  viewerId?: string | null
  onClose: () => void
}

function LastFailure({ row, viewerId }: { row: AdminAgentRow; viewerId?: string | null }) {
  const failure = row.last_failure
  if (!row.failed || !failure) return null
  const own = Boolean(viewerId) && viewerId === row.owner_id
  return (
    <Section title="Why it failed">
      <p className="tw:m-0">{failure.reason || 'The run did not say why.'}</p>
      <small className="tw:text-muted-foreground">
        {failure.at && (
          <>
            Last failed <Timestamp value={failure.at} />
            {' · '}
          </>
        )}
        {own ? (
          <AppLink
            href={`/agents?open=${encodeURIComponent(row.id)}&run=${encodeURIComponent(failure.run_id)}`}
          >
            Open the run
          </AppLink>
        ) : (
          `Only ${ownerShortName(row)} can open its runs.`
        )}
      </small>
    </Section>
  )
}

export function AgentPanel({ row, brand, history, viewerId, onClose }: AgentPanelProps) {
  const owner = row ? ownerLabel(row) : ''
  return (
    <SidePanel
      open={row !== null}
      onOpenChange={(open) => !open && onClose()}
      lead={
        row ? (
          <AgentAvatar
            seed={row.id}
            kind={
              row.is_default
                ? 'default'
                : glassEnabled() && row.owner_state === 'deactivated'
                  ? 'gone'
                  : 'named'
            }
            size={40}
            state={glassEnabled() ? adminAvatarState(row) : undefined}
            look={row.avatar}
          />
        ) : undefined
      }
      title={row ? agentName(row, brand) : ''}
      subtitle={
        row
          ? [
              row.owner_state === 'unknown' ? owner : `Owned by ${owner}`,
              adminAgentStatus(row)?.label,
            ]
              .filter(Boolean)
              .join(' · ')
          : undefined
      }
      footer={
        <ButtonInline asChild variant="link">
          <AppLink href="/admin/access">Change who can use it on Access</AppLink>
        </ButtonInline>
      }
    >
      {row && (
        <div className="tw:flex tw:flex-col tw:gap-6 tw:py-4">
          <FactList
            facts={[
              {
                label: 'Role',
                value:
                  row.role ||
                  (row.is_default ? 'Built in · every chat starts here' : 'No role yet'),
              },
            ]}
          />
          <LastFailure row={row} viewerId={viewerId} />
          <Section title="What it can reach">
            <ReachGroups row={row} />
          </Section>
          {row.pending_shares.length > 0 && (
            <Section title={SHARING_PENDING}>
              <div className="tw:flex tw:flex-col tw:gap-2">
                {row.pending_shares.map((request) => (
                  <PendingBlock key={request.request_id} row={row} request={request} />
                ))}
              </div>
            </Section>
          )}
          <Section title={SHARING_FIELD}>
            {!row.shares_known ? (
              <small>Could not be read.</small>
            ) : row.shares.length === 0 ? (
              <small>Only {ownerShortName(row)} for now.</small>
            ) : (
              <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-2 tw:p-0">
                {row.shares.map((s) => (
                  <ShareLine key={`${s.group_id ?? s.group}`} share={s} />
                ))}
              </ul>
            )}
          </Section>
          <Section title="History">
            <History
              query={history}
              ownerName={row.owner_state === 'missing' ? owner : ownerShortName(row)}
            />
          </Section>
        </div>
      )}
    </SidePanel>
  )
}

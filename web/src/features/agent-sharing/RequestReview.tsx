import { Avatar, Button, Collapsible, StatusDot, Tooltip, TooltipProvider } from '@keboola/design'
import {
  ArrowUpRight,
  ChevronRight,
  CirclePlus,
  Globe,
  History as HistoryIcon,
  KeyRound,
  Maximize2,
  PenLine,
  TriangleAlert,
  UserRound,
} from '@keboola/design/icons'
import type { UseQueryResult } from '@tanstack/react-query'
import { useId, type ReactNode } from 'react'
import { KindTile, Note, SidePanel, StateView, type KindTileProps } from '../../patterns'
import { McpIcon } from '../mcp-sources/McpIcon'
import { History, ShareLine, reachSummary } from '../admin-agents/AgentPanel'
import { firstName, ownerLabel, type PendingActions } from '../admin-agents/PendingBlock'
import type { AgentShareHistory, SharePreview, SharePreviewItem } from '../admin-agents/types'
import { formatDay } from '../admin-agents/format'
import { STALE_CLASS } from './RequestList'
import {
  AREA_LABEL,
  agoText,
  areaBlocks,
  attentionRows,
  metaParts,
  newMeter,
  possessive,
  type AttentionIcon,
  type AttentionRow,
} from './reviewModel'
import {
  ageText,
  askedByOwner,
  askerName,
  audienceName,
  isStale,
  ownerIsGone,
  peopleCount,
  peopleIn,
  waitingMs,
  type ShareRequest,
} from './requests'

export interface RequestReviewProps {
  /** The request under review; the panel is closed when null. */
  item: ShareRequest | null
  /** The agent's other waiting requests. */
  others: ShareRequest[]
  /** What the requested group would get; idle while nothing is open. */
  preview: UseQueryResult<SharePreview>
  history: UseQueryResult<AgentShareHistory>
  actions: PendingActions
  onSwitch: (item: ShareRequest) => void
  onClose: () => void
  /** Decision dialogs: rendered inside the panel so they stack above it. */
  dialogs: ReactNode
}

type ItemKind = KindTileProps['kind']

/** The kind mark behind each item type; connections carry their own logo instead. */
const KIND_FOR_TYPE: Record<Exclude<SharePreviewItem['type'], 'connection'>, ItemKind> = {
  data_package: 'data',
  table: 'data',
  collection: 'library',
  memory_domain: 'memory',
  skill: 'skill',
}

/** Kinds for the “also uses its owner’s access to” chips, where one fits. */
const KIND_FOR_ACCESS: Record<string, ItemKind> = {
  'other agents': 'agent',
  'store items': 'skill',
}

const OWNER_STATE_LABEL: Record<string, string> = {
  active: 'Active',
  deactivated: 'Deactivated',
  missing: 'Account removed',
  system: 'System account',
}

const ATTENTION_ICON: Record<AttentionIcon, ReactNode> = {
  key: <KeyRound aria-hidden />,
  plus: <CirclePlus aria-hidden />,
  globe: <Globe aria-hidden />,
  grow: <Maximize2 aria-hidden />,
  pencil: <PenLine aria-hidden />,
  person: <UserRound aria-hidden />,
  draft: <TriangleAlert aria-hidden />,
}

/** The things to weigh before deciding: a fact and what it means, one per row. */
function Attention({ rows }: { rows: AttentionRow[] }) {
  if (rows.length === 0) return null
  return (
    <ul className="rv-attn" data-testid="review-flags">
      {rows.map((row) => (
        <li key={row.id} className="rv-attn__row" data-tone={row.tone}>
          {ATTENTION_ICON[row.icon]}
          <div>
            <div>{row.title}</div>
            {row.detail && <div className="rv-attn__detail">{row.detail}</div>}
          </div>
        </li>
      ))}
    </ul>
  )
}

function Mark({ item }: { item: SharePreviewItem }) {
  if (item.type === 'connection')
    return (
      <McpIcon
        slug={item.catalog_slug}
        name={item.name}
        size={32}
        hasIcon={item.has_icon ?? false}
      />
    )
  return <KindTile kind={KIND_FOR_TYPE[item.type]} size={32} />
}

/** “New” / “Has it” for the requested group; nothing when the group says nothing. */
function statusFor(
  item: SharePreviewItem,
  everyone: boolean,
): { label: string; fresh: boolean } | null {
  if (item.group_has === false) return { label: 'New', fresh: true }
  if (item.group_has === true) return { label: 'Has it', fresh: false }
  // Memory grants are not listed per group, so this is an honest “unknown”.
  if (item.type === 'memory_domain' && !everyone) return { label: 'Can’t tell', fresh: false }
  return null
}

function Status({ id, status }: { id: string; status: { label: string; fresh: boolean } }) {
  return (
    <span id={id} className="rv-status" data-fresh={status.fresh ? '' : undefined}>
      <StatusDot status={status.fresh ? 'info' : 'neutral'} />
      {status.label}
    </span>
  )
}

function ManifestRow({
  item,
  owner,
  everyone,
}: {
  item: SharePreviewItem
  owner: string
  everyone: boolean
}) {
  const id = useId()
  const meta = metaParts(item)
  const tags: ReactNode[] = []
  if (item.acts_as_owner)
    tags.push(
      <span key="acts" className="rv-tag">
        <KeyRound aria-hidden />
        As {owner}
      </span>,
    )
  if (item.can_change_data)
    tags.push(
      <span key="change" className="rv-tag">
        <PenLine aria-hidden />
        Changes data
      </span>,
    )
  const status = statusFor(item, everyone)
  const link = !!item.href
  const body = (
    <>
      <Mark item={item} />
      <div style={{ minWidth: 0 }}>
        <div id={`${id}-n`} className="rv-it__name">
          <span>{item.name}</span>
          {link && <ArrowUpRight className="rv-it__go" aria-hidden />}
        </div>
        {(meta.lead || meta.names.length > 0) && (
          <div id={`${id}-m`} className="rv-it__meta">
            {meta.lead}
            {meta.names.length > 0 && ' · '}
            {meta.names.map((n, i) => (
              <span key={n}>
                {i > 0 && ', '}
                <code>{n}</code>
              </span>
            ))}
            {meta.tail && ` ${meta.tail}`}
          </div>
        )}
      </div>
      {(tags.length > 0 || status) && (
        <div className="rv-it__aside">
          {tags}
          {status && <Status id={`${id}-s`} status={status} />}
        </div>
      )}
    </>
  )
  return (
    <li data-testid="share-item">
      {link ? (
        <a
          className="rv-it"
          href={item.href ?? undefined}
          aria-labelledby={`${id}-n`}
          aria-describedby={`${id}-m${status ? ` ${id}-s` : ''}`}
        >
          {body}
        </a>
      ) : (
        <div className="rv-it">{body}</div>
      )}
    </li>
  )
}

function NewMeter({ items }: { items: readonly SharePreviewItem[] }) {
  const meter = newMeter(items)
  if (!meter) return null
  const pct = meter.total > 0 ? (meter.fresh / meter.total) * 100 : 0
  return (
    <Tooltip
      tooltip="How many of the things listed below the group doesn’t have yet."
      triggerAsChild
    >
      <span className="rv-meter">
        <span aria-hidden className="rv-meter__bar">
          <i className="rv-meter__new" style={{ width: `${pct}%` }} />
          <i className="rv-meter__rest" style={{ width: `${100 - pct}%` }} />
        </span>
        <span>
          {meter.fresh} new of {meter.total}
        </span>
      </span>
    </Tooltip>
  )
}

function Preview({ item, query }: { item: ShareRequest; query: UseQueryResult<SharePreview> }) {
  const owner = item.row.owner_name ? firstName(item.row.owner_name) : 'the owner'
  const everyone = item.request.is_everyone
  let body: ReactNode
  let meter: ReactNode = null
  if (query.isPending) {
    body = <StateView state="loading" message="Loading what it can use…" />
  } else if (query.isError) {
    // Today's name lists: less to go on, but never a blank panel.
    body = (
      <>
        <div>{reachSummary(item.row)}</div>
        <small className="rv-muted">
          The details couldn’t be loaded, so this is the short version.
        </small>
      </>
    )
  } else {
    const preview = query.data
    const blocks = areaBlocks(preview)
    meter = <NewMeter items={preview.items} />
    const notes = (
      <>
        {preview.owner_only_connections.length > 0 && (
          <small className="rv-muted">
            {preview.owner_only_connections.join(', ')} can only be used by {owner}, so{' '}
            {preview.owner_only_connections.length === 1 ? 'it isn’t' : 'they aren’t'} included.
          </small>
        )}
        {preview.other_access.length > 0 && (
          <div className="rv-also">
            Also uses {possessive(owner)} access to
            {preview.other_access.map((label) => {
              const kind = KIND_FOR_ACCESS[label]
              return (
                <span key={label} className="rv-chip" data-kind={kind}>
                  {kind && <KindTile kind={kind} size={20} />}
                  {label}
                </span>
              )
            })}
          </div>
        )}
      </>
    )
    body =
      blocks.length === 0 ? (
        <div className="rv-body">
          <div>Nothing attached, so it reaches nothing.</div>
          {notes}
        </div>
      ) : (
        <div className="rv-body">
          <div className="rv-man">
            {blocks.map(({ area, rows, open, unresolved, more }) => (
              <div key={area} className="rv-area" data-testid={`area-${area}`}>
                <div className="rv-grp">
                  <h4>
                    {rows.length > 0 ? `${AREA_LABEL[area]} · ${rows.length}` : AREA_LABEL[area]}
                  </h4>
                  {open && (
                    <Tooltip
                      tooltip={`Today’s list. It grows whenever ${owner} gets more access.`}
                      triggerAsChild
                    >
                      <span className="rv-grp__open">
                        <Maximize2 aria-hidden />
                        All of {possessive(owner)} {area}
                      </span>
                    </Tooltip>
                  )}
                </div>
                {unresolved && <div className="rv-area__note">The {area} couldn’t be listed.</div>}
                {rows.length > 0 && (
                  <ul className="rv-items">
                    {rows.map((row) => (
                      <ManifestRow
                        key={`${row.type}:${row.id}`}
                        item={row}
                        owner={owner}
                        everyone={everyone}
                      />
                    ))}
                  </ul>
                )}
                {more > 0 && <div className="rv-area__note">and {more} more</div>}
              </div>
            ))}
          </div>
          {notes}
        </div>
      )
  }
  return (
    <section className="rv-section">
      <div className="rv-sh">
        <h3 className="rv-heading">
          What they’d get{' '}
          <span>through {item.row.owner_name ? `${owner}’s` : 'the owner’s'} access</span>
        </h3>
        {meter}
      </div>
      {body}
    </section>
  )
}

/** The most recent decline with a reason, for any group: context before
    approving something an admin already turned down once. */
function PastDeclines({ history }: { history: UseQueryResult<AgentShareHistory> }) {
  const declined = (history.data?.events ?? [])
    .filter((e) => e.kind === 'declined' && e.note)
    .sort((a, b) => (b.at ?? '').localeCompare(a.at ?? ''))
  const [latest, ...rest] = declined
  if (!latest) return null
  const day = formatDay(latest.at)
  return (
    <div className="rv-prior">
      <HistoryIcon aria-hidden />
      <span>
        Declined for {latest.is_everyone ? 'everyone' : latest.group}
        {day ? ` on ${day}` : ''}: “{latest.note}”
        {rest.length > 0 ? ` and ${rest.length} more` : ''}
      </span>
    </div>
  )
}

/** A full-width folded row: the title, a hint at the answer, a chevron. */
function Fold({ title, hint, children }: { title: string; hint?: string; children: ReactNode }) {
  return (
    <Collapsible className="rv-fold">
      <Collapsible.Trigger className="rv-fold__trigger">
        {title}
        <span className="rv-fold__hint">
          {hint}
          <ChevronRight className="rv-fold__chev" aria-hidden />
        </span>
      </Collapsible.Trigger>
      <Collapsible.Content className="rv-fold__content">{children}</Collapsible.Content>
    </Collapsible>
  )
}

function OwnerLine({ row }: { row: ShareRequest['row'] }) {
  const gone = ownerIsGone(row)
  return (
    <>
      <Avatar
        user={{ name: row.owner_name ?? undefined, email: row.owner_email ?? undefined }}
        size={20}
      />
      <span>{ownerLabel(row)}</span>
      <span className="rv-owner-state" data-gone={gone ? '' : undefined}>
        <StatusDot
          status={gone ? 'destructive' : row.owner_state === 'active' ? 'success' : 'neutral'}
        />
        {OWNER_STATE_LABEL[row.owner_state] ?? row.owner_state}
      </span>
    </>
  )
}

/** The audience strip: who would get it. */
function Audience({ item }: { item: ShareRequest }) {
  const { request } = item
  return (
    <div className="rv-aud">
      <div className="rv-aud__who">
        <KindTile kind="group">
          {request.is_everyone ? <Globe className="rv-aud__globe" aria-hidden /> : undefined}
        </KindTile>
        {audienceName(request)}
      </div>
      <small className="rv-muted rv-small">
        {request.is_everyone ? peopleIn(request) : peopleCount(request)}
      </small>
    </div>
  )
}

/** The review of one share request: what the group would be able to use, then
    the decision in a footer that stays put. */
export function RequestReview({
  item,
  others,
  preview,
  history,
  actions,
  onSwitch,
  onClose,
  dialogs,
}: RequestReviewProps) {
  const now = Date.now()
  const target = item ? audienceName(item.request) : ''
  const owner = item ? firstName(item.row.owner_name) : ''
  const who = item?.row.owner_name ? owner : 'The owner'
  const gone = item ? ownerIsGone(item.row) : false
  const askedMs = item ? waitingMs(item.request, now) : 0
  const sharedWith = item?.row.shares ?? []
  const events = history.data?.events.length
  return (
    <SidePanel
      open={item !== null}
      onOpenChange={(open) => !open && onClose()}
      lead={<KindTile kind="agent" size={44} />}
      title={
        item ? `Let ${item.request.is_everyone ? 'everyone' : target} use ${item.row.name}?` : ''
      }
      subtitle={
        item && (
          <span className="rv-asked">
            <Avatar
              user={
                askedByOwner(item.row, item.request)
                  ? {
                      name: item.row.owner_name ?? undefined,
                      email: item.row.owner_email ?? undefined,
                    }
                  : { name: undefined, email: item.request.requested_by_email ?? undefined }
              }
              size={20}
            />
            <span>
              {askerName(item.row, item.request)} asked · {agoText(askedMs, ageText(askedMs))}
            </span>
          </span>
        )
      }
      footer={
        item && (
          <div className="rv-footer">
            <small className="rv-muted">
              {gone
                ? 'Decline it, or leave it waiting until someone takes over the agent.'
                : `${who} gets a notification either way.`}
            </small>
            <div className="rv-footer__buttons">
              <Button
                type="button"
                variant="outline"
                disabled={actions.busy}
                onClick={() => actions.onDecline(item.row, item.request)}
              >
                Decline…
              </Button>
              <Button
                type="button"
                variant="primary"
                disabled={actions.busy || gone}
                onClick={() => actions.onApprove(item.row, item.request, preview.data)}
              >
                Approve…
              </Button>
            </div>
          </div>
        )
      }
    >
      {item && (
        <TooltipProvider>
          <div className="rv">
            <Audience item={item} />
            <div className="rv-section">
              <Attention rows={attentionRows(item, preview.data)} />
              <PastDeclines history={history} />
              {gone && (
                <Note tone="warn">
                  {item.row.owner_state === 'missing'
                    ? 'The owner’s account no longer exists.'
                    : `${ownerLabel(item.row)}’s account is deactivated.`}{' '}
                  The agent can’t answer anyone until it has a new owner.
                </Note>
              )}
            </div>
            <Preview item={item} query={preview} />
            <section className="rv-section">
              <h3 className="rv-heading">About the agent</h3>
              <dl className="rv-dl">
                <dt>Role</dt>
                <dd>{item.row.role || 'No role yet'}</dd>
                <dt>Owner</dt>
                <dd>
                  <OwnerLine row={item.row} />
                </dd>
                <dt>Status</dt>
                <dd>{item.row.status === 'ready' ? 'Ready' : 'Draft'}</dd>
              </dl>
            </section>
            {others.length > 0 && (
              <section className="rv-section">
                <h3 className="rv-heading">Also waiting for this agent</h3>
                <ul className="rv-waiting">
                  {others.map((o) => {
                    const ms = waitingMs(o.request, now)
                    return (
                      <li key={o.request.request_id}>
                        <Button
                          type="button"
                          variant="outline"
                          className="rv-wait"
                          onClick={() => onSwitch(o)}
                        >
                          <span className="rv-wait__who">
                            {[audienceName(o.request), peopleCount(o.request)]
                              .filter(Boolean)
                              .join(' · ')}
                          </span>
                          <small className={isStale(ms) ? STALE_CLASS : 'rv-muted'}>
                            waiting {ageText(ms)}
                          </small>
                        </Button>
                      </li>
                    )
                  })}
                </ul>
              </section>
            )}
            <Fold
              title="Who can use it now"
              hint={
                !item.row.shares_known
                  ? 'Unknown'
                  : sharedWith.length === 0
                    ? `Only ${owner}`
                    : `${sharedWith.length} ${sharedWith.length === 1 ? 'group' : 'groups'}`
              }
            >
              {!item.row.shares_known ? (
                <small>Could not be read.</small>
              ) : sharedWith.length === 0 ? (
                <small>Only {owner} for now.</small>
              ) : (
                <ul className="rv-waiting">
                  {sharedWith.map((s) => (
                    <ShareLine key={`${s.group_id ?? s.group}`} share={s} />
                  ))}
                </ul>
              )}
            </Fold>
            <Fold
              title="History"
              hint={
                events === undefined ? undefined : `${events} ${events === 1 ? 'event' : 'events'}`
              }
            >
              <History query={history} ownerName={owner} />
            </Fold>
          </div>
        </TooltipProvider>
      )}
      {dialogs}
    </SidePanel>
  )
}

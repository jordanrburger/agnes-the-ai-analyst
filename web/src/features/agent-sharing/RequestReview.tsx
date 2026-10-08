import {
  Avatar,
  Button,
  ButtonInline,
  Collapsible,
  StatusDot,
  TextInput,
  Tooltip,
  TooltipProvider,
} from '@keboola/design'
import {
  ArrowUpRight,
  Check,
  ChevronRight,
  CircleMinus,
  FileText,
  Globe,
  History as HistoryIcon,
  KeyRound,
  Maximize2,
  PenLine,
  Plug,
  Search,
  UserX,
} from '@keboola/design/icons'
import { useRouteContext } from '@tanstack/react-router'
import type { UseQueryResult } from '@tanstack/react-query'
import { useId, useMemo, useState, type ReactNode } from 'react'
import { KindTile, SidePanel, StateView, type KindTileProps } from '../../patterns'
import { McpIcon } from '../mcp-sources/McpIcon'
import { adminAgentsApi } from '../admin-agents/api'
import { History, ShareLine, reachSummary } from '../admin-agents/AgentPanel'
import { firstName, ownerLabel, type PendingActions } from '../admin-agents/PendingBlock'
import type { AgentShareHistory, SharePreview, SharePreviewItem } from '../admin-agents/types'
import { formatDay } from '../admin-agents/format'
import { useGroupMembers } from './api'
import { STALE_CLASS } from './RequestList'
import {
  AREA_LABEL,
  MEMBER_PEEK,
  SMALL_GROUP,
  agoText,
  areaBlocks,
  areaSummary,
  attentionRows,
  hiddenLabel,
  initialFold,
  memberView,
  metaParts,
  newSummary,
  possessive,
  tailLabel,
  toggleFold,
  visibleRows,
  type AreaBlock,
  type AttentionIcon,
  type AttentionRow,
  type Fold,
  type Member,
  type NewSummary,
} from './reviewModel'
import {
  ageText,
  askedByOwner,
  askerName,
  audienceName,
  isStale,
  ownerIsGone,
  peopleCount,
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
  globe: <Globe aria-hidden />,
  grow: <Maximize2 aria-hidden />,
  pencil: <PenLine aria-hidden />,
  userx: <UserX aria-hidden />,
  draft: <FileText aria-hidden />,
  empty: <CircleMinus aria-hidden />,
}

/** The tray of things to weigh: one row each, the subject first. */
function Attention({ rows }: { rows: AttentionRow[] }) {
  if (rows.length === 0) return null
  return (
    <ul className="rv-attn" data-testid="review-flags">
      {rows.map((row) => (
        <li key={row.id} className="rv-attn__row" data-tone={row.tone}>
          <span className="rv-attn__ic" aria-hidden>
            {ATTENTION_ICON[row.icon]}
          </span>
          <div className="rv-attn__text">
            <div>
              <b>{row.subject}</b>
              {row.predicate && ` ${row.predicate}`}
            </div>
            {row.detail && <small>{row.detail}</small>}
          </div>
        </li>
      ))}
    </ul>
  )
}

function NewMeter({ summary }: { summary: NewSummary }) {
  const pct = (summary.fresh / summary.checked) * 100
  return (
    <Tooltip
      tooltip="How many of the things listed below the group doesn’t have yet."
      triggerAsChild
    >
      <span className="rv-meter" aria-hidden>
        <span className="rv-meter__bar">
          <i className="rv-meter__new" style={{ width: `${pct}%` }} />
          <i className="rv-meter__rest" style={{ width: `${100 - pct}%` }} />
        </span>
      </span>
    </Tooltip>
  )
}

/** Under the list: how much of what it opens is new for the group. With nothing new
    and nothing risky it is the whole answer, and says so as a calm green row. */
function NewLine({
  summary,
  target,
  alone,
}: {
  summary: NewSummary
  target: string
  alone: boolean
}) {
  if (alone && summary.fresh === 0)
    return (
      <div className="rv-ok" data-testid="review-ok">
        <span className="rv-attn__ic" data-tone="ok" aria-hidden>
          <Check />
        </span>
        <div className="rv-attn__text">
          <div>
            <b>Nothing new for {target}</b>
          </div>
          <small>
            They already have all {summary.checked} {summary.checked === 1 ? 'item' : 'items'}.
            {summary.unchecked ? ` ${summary.unchecked}` : ''}
          </small>
        </div>
      </div>
    )
  return (
    <div className="rv-sumline" data-alone={alone ? '' : undefined} data-testid="review-new">
      <span>
        {summary.fresh === 0 ? (
          <>
            <b>Nothing new</b> for {target}
          </>
        ) : (
          <>
            <b>
              {summary.fresh} of {summary.checked}
            </b>{' '}
            {summary.fresh === 1 ? 'is' : 'are'} new for {target}
          </>
        )}
        {summary.unchecked && <small className="rv-muted"> {summary.unchecked}</small>}
      </span>
      <NewMeter summary={summary} />
    </div>
  )
}

function Mark({ item }: { item: SharePreviewItem }) {
  if (item.type === 'connection') {
    // A logo only when the catalog has one; otherwise a neutral tile, not a guessed monogram.
    if (item.catalog_slug && item.has_icon)
      return <McpIcon slug={item.catalog_slug} name={item.name} size={32} hasIcon />
    return (
      <KindTile kind="group" size={32}>
        <Plug aria-hidden />
      </KindTile>
    )
  }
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

/** A package's table names, for the hover list over its count. */
function TableList({ names, more }: { names: string[]; more: number }) {
  const SHOWN = 15
  const rest = names.length - SHOWN + more
  return (
    <span className="rv-tables">
      {names.slice(0, SHOWN).map((n) => (
        <code key={n}>{n}</code>
      ))}
      {rest > 0 && <span>and {rest} more</span>}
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
  // Descriptions run long: two lines, the whole text on hover. Counts do not.
  const described = item.type !== 'data_package' && item.type !== 'connection'
  const lead =
    meta.tables.length > 0 ? (
      <Tooltip tooltip={<TableList names={meta.tables} more={meta.moreTables} />} triggerAsChild>
        <span className="rv-it__count" tabIndex={0}>
          {meta.lead}
        </span>
      </Tooltip>
    ) : (
      meta.lead
    )
  const body = (
    <>
      <Mark item={item} />
      <div style={{ minWidth: 0 }}>
        <div id={`${id}-n`} className="rv-it__name">
          <span>{item.name}</span>
          {link && <ArrowUpRight className="rv-it__go" aria-hidden />}
        </div>
        {(meta.lead || tags.length > 0) && (
          <div
            id={`${id}-m`}
            className="rv-it__meta"
            data-clamp={described ? '' : undefined}
            title={described ? meta.lead : undefined}
          >
            {tags}
            {meta.lead && <span className="rv-it__lead">{lead}</span>}
          </div>
        )}
      </div>
      {!everyone && (
        <div className="rv-it__status">{status && <Status id={`${id}-s`} status={status} />}</div>
      )}
    </>
  )
  return (
    <li data-testid="share-item">
      {link ? (
        <a
          className="rv-it"
          data-plain={everyone ? '' : undefined}
          href={item.href ?? undefined}
          aria-labelledby={`${id}-n`}
          aria-describedby={`${id}-m${status ? ` ${id}-s` : ''}`}
        >
          {body}
        </a>
      ) : (
        <div className="rv-it" data-plain={everyone ? '' : undefined}>
          {body}
        </div>
      )}
    </li>
  )
}

/** One area: a header that says what is inside and folds it, then its rows, risky
    and new first. */
function AreaSection({
  block,
  owner,
  everyone,
}: {
  block: AreaBlock
  owner: string
  everyone: boolean
}) {
  const { area, stats, open, unresolved } = block
  const [fold, setFold] = useState<Fold>(() => initialFold(block, everyone))
  const { shown, hidden } = visibleRows(block, fold)
  const summary = areaSummary(block, owner, everyone)
  const tail = fold === 'closed' ? null : tailLabel(block, everyone)
  return (
    <Collapsible
      className="rv-area"
      data-testid={`area-${area}`}
      open={fold !== 'closed'}
      onOpenChange={(next) => setFold(next ? toggleFold(block, 'closed') : 'closed')}
    >
      <h4 className="rv-grp">
        <Collapsible.Trigger className="rv-grp__btn">
          <ChevronRight className="rv-grp__chev" aria-hidden />
          <span className="rv-grp__title">
            {stats.total > 0 ? `${AREA_LABEL[area]} · ${stats.total}` : AREA_LABEL[area]}
          </span>
          <span className="rv-grp__sum">
            {summary.risks.map((r) => (
              <span key={r.kind} className="rv-tag">
                {r.kind === 'change' ? <PenLine aria-hidden /> : <KeyRound aria-hidden />}
                {r.label}
              </span>
            ))}
            {summary.fresh && <span className="rv-grp__new">{summary.fresh}</span>}
            {summary.rest && (
              <span>
                {summary.fresh ? '· ' : ''}
                {summary.rest}
              </span>
            )}
          </span>
        </Collapsible.Trigger>
      </h4>
      <Collapsible.Content>
        {open && (
          <div className="rv-area__note">
            Today’s list. It grows whenever {owner} gets more access.
          </div>
        )}
        {unresolved && <div className="rv-area__note">The {area} couldn’t be listed.</div>}
        {shown.length > 0 && (
          <ul className="rv-items">
            {shown.map((row) => (
              <ManifestRow
                key={`${row.type}:${row.id}`}
                item={row}
                owner={owner}
                everyone={everyone}
              />
            ))}
          </ul>
        )}
        {fold === 'partial' && hidden.length > 0 && (
          <ButtonInline
            type="button"
            variant="custom"
            color="custom"
            className="rv-more"
            onClick={() => setFold('all')}
          >
            <ChevronRight aria-hidden />
            {hiddenLabel(hidden, everyone)}
          </ButtonInline>
        )}
        {tail && <div className="rv-area__note">{tail}</div>}
      </Collapsible.Content>
    </Collapsible>
  )
}

function Preview({ item, query }: { item: ShareRequest; query: UseQueryResult<SharePreview> }) {
  const owner = item.row.owner_name ? firstName(item.row.owner_name) : 'the owner'
  const everyone = item.request.is_everyone
  let body: ReactNode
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
    // “Other agents” is on every request, so alone it says nothing.
    const others = preview.other_access.filter(
      (label) => !(label === 'other agents' && preview.other_access.length === 1),
    )
    const notes = (
      <>
        {preview.owner_only_connections.length > 0 && (
          <small className="rv-muted">
            {preview.owner_only_connections.join(', ')} can only be used by {owner}, so{' '}
            {preview.owner_only_connections.length === 1 ? 'it isn’t' : 'they aren’t'} included.
          </small>
        )}
        {others.length > 0 && (
          <div className="rv-also">
            Also uses {possessive(owner)} access to
            {others.map((label) => {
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
    // Nothing attached is said once, in the attention list; only the notes remain.
    if (blocks.length === 0 && preview.owner_only_connections.length + others.length === 0)
      return null
    body = (
      <div className="rv-body">
        {blocks.length > 0 && (
          <div className="rv-man">
            {blocks.map((block) => (
              <AreaSection key={block.area} block={block} owner={owner} everyone={everyone} />
            ))}
          </div>
        )}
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

function MemberRow({ member, owner }: { member: Member; owner: boolean }) {
  const off = member.active === false
  return (
    <li className="rv-mem__p" data-off={off ? '' : undefined}>
      <Avatar user={{ name: member.name ?? undefined, email: member.email }} size={22} />
      <span className="rv-mem__who">
        {member.name || member.email}
        {member.name && <small>{member.email}</small>}
      </span>
      {(owner || off) && <span className="rv-mem__tag">{owner ? 'Owner' : 'Deactivated'}</span>}
    </li>
  )
}

/** The people in the requested group: the whole list for a small one, search and a
    peek for a big one. Fetched only once the strip is opened. */
function Members({ item }: { item: ShareRequest }) {
  const { api } = useRouteContext({ from: '__root__' })
  const client = useMemo(() => adminAgentsApi(api), [api])
  const query = useGroupMembers(client, item.request.group_id, true)
  const [search, setSearch] = useState('')
  const [all, setAll] = useState(false)
  if (query.isPending) return <div className="rv-mem__note">Loading people…</div>
  if (query.isError)
    return (
      <div className="rv-mem__note">
        The people couldn’t be loaded.{' '}
        <ButtonInline type="button" onClick={() => void query.refetch()}>
          Try again
        </ButtonInline>
      </div>
    )
  const view = memberView(query.data, item.row.owner_id ?? null)
  if (view.ordered.length === 0) return <div className="rv-mem__note">No one is in this group.</div>
  const big = view.ordered.length > SMALL_GROUP
  const term = search.trim().toLowerCase()
  const list = !big
    ? view.ordered
    : term
      ? view.ordered.filter((m) => `${m.name ?? ''} ${m.email}`.toLowerCase().includes(term))
      : all
        ? view.ordered
        : view.ordered.slice(0, MEMBER_PEEK)
  return (
    <div className="rv-mem">
      {big && (
        <TextInput
          prefix={<Search aria-hidden />}
          value={search}
          onValueChange={setSearch}
          placeholder={`Search ${view.counted} people`}
          aria-label={`Search ${view.counted} people`}
        />
      )}
      <ul className="rv-mem__list" data-scroll={big && (all || term) ? '' : undefined}>
        {list.map((m) => (
          <MemberRow key={m.user_id} member={m} owner={m.user_id === item.row.owner_id} />
        ))}
      </ul>
      {big && list.length === 0 && <div className="rv-mem__note">No one matches.</div>}
      {big && (
        <div className="rv-mem__more">
          {!all && !term ? (
            <ButtonInline type="button" onClick={() => setAll(true)}>
              Show all {view.counted}
            </ButtonInline>
          ) : (
            <span />
          )}
          <a
            className="rv-link"
            href={`/admin/access?group=${encodeURIComponent(item.request.group_id ?? '')}`}
          >
            Open group in Access ›
          </a>
        </div>
      )}
    </div>
  )
}

/** The audience strip: who would get it. For a group it opens in place to show who is
    in it; for Everyone it points to the People page instead of listing the instance. */
function Audience({ item }: { item: ShareRequest }) {
  const { request } = item
  const [open, setOpen] = useState(false)
  const people = peopleCount(request)
  const who = (
    <span className="rv-aud__who">
      <KindTile kind="group" size={32}>
        {request.is_everyone ? <Globe className="rv-aud__globe" aria-hidden /> : undefined}
      </KindTile>
      <span className="rv-aud__name">{audienceName(request)}</span>
    </span>
  )
  if (request.is_everyone)
    return (
      <div className="rv-aud">
        <div className="rv-aud__top">
          {who}
          <a className="rv-aud__count rv-link" href="/admin/users">
            {people ? `${people} · ` : ''}People ›
          </a>
        </div>
      </div>
    )
  return (
    <Collapsible className="rv-aud" open={open} onOpenChange={setOpen}>
      <Collapsible.Trigger className="rv-aud__top">
        {who}
        <span className="rv-aud__count">
          {people && <span>{people}</span>}
          <ChevronRight className="rv-aud__chev" aria-hidden />
        </span>
      </Collapsible.Trigger>
      <Collapsible.Content>{request.group_id && <Members item={item} />}</Collapsible.Content>
    </Collapsible>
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
  const rows = item ? attentionRows(item, preview.data) : []
  const summary = preview.data ? newSummary(preview.data) : null
  const askedMs = item ? waitingMs(item.request, now) : 0
  const sharedWith = item?.row.shares ?? []
  const events = history.data?.events.length
  return (
    <SidePanel
      open={item !== null}
      onOpenChange={(open) => !open && onClose()}
      lockEscape={Boolean(dialogs)}
      lead={
        <span className="rv-lead">
          <KindTile kind="agent" size={44} />
        </span>
      }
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
          <TooltipProvider>
            <div className="rv-footer">
              {!gone && (
                <small className="rv-muted rv-footer__hint">
                  {who} gets a notification either way.
                </small>
              )}
              <div className="rv-footer__buttons">
                <Button
                  type="button"
                  variant="outline"
                  disabled={actions.busy}
                  onClick={() => actions.onDecline(item.row, item.request)}
                >
                  Decline…
                </Button>
                {gone ? (
                  <Tooltip
                    tooltip="The owner is deactivated, so the agent can’t answer anyone."
                    triggerAsChild
                  >
                    <span className="rv-tip" tabIndex={0}>
                      <Button type="button" variant="primary" disabled>
                        Approve…
                      </Button>
                    </span>
                  </Tooltip>
                ) : (
                  <Button
                    type="button"
                    variant="primary"
                    disabled={actions.busy}
                    onClick={() => actions.onApprove(item.row, item.request, preview.data)}
                  >
                    Approve…
                  </Button>
                )}
              </div>
            </div>
          </TooltipProvider>
        )
      }
    >
      {item && (
        <TooltipProvider>
          <div className="rv">
            <Audience item={item} />
            <div className="rv-section">
              <Attention rows={rows} />
              {summary && (
                <NewLine
                  summary={summary}
                  target={audienceName(item.request)}
                  alone={rows.length === 0}
                />
              )}
              <PastDeclines history={history} />
            </div>
            <Preview key={item.request.request_id} item={item} query={preview} />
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

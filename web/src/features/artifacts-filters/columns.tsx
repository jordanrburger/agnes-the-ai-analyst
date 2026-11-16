import { AppLink } from '../../patterns/AppLink'
import { Badge, Button, Checkbox, DropdownMenu, Toggle, Tooltip } from '@keboola/design'
import { PersonAvatar } from '../../patterns/PersonAvatar'
import {
  Activity,
  Bot,
  Building2,
  EllipsisIcon,
  Eye,
  Globe,
  Lock,
  MessageSquare,
  Shield,
  Users,
  FolderIcon,
  TagIcon,
} from '@keboola/design/icons'
import {
  Fragment,
  useEffect,
  useRef,
  useState,
  type MouseEvent,
  type ReactNode,
  type Ref,
} from 'react'
import {
  formatExact,
  formatTimestamp,
  KindTile,
  SpaceFolderCard,
  StatusMark,
  TagChip,
  type Column,
} from '../../patterns'
import { readableName } from '../library/ask'
import { useLookNext } from '../../patterns/look'
import { STATUS_WORDS } from '../../patterns/statusWords'
import {
  KIND_HINTS,
  NOT_PUBLISHED,
  SPACE,
  kindOf,
  appStatus,
  isUnpublished,
  visibleAsAdmin,
} from './appRows'
import { Snippet } from './Snippet'
import { coverImageUrl } from './ArtifactPreview'

import { T } from './styles'
import type { ArtifactRowData } from './types'
import type { Property } from './Display'
import { artifactCount } from '../artifact-detail/InSpaces'
import { pluralWord, pluralize } from '../../patterns/pluralize'

const EXPIRY_WARNING_DAYS = 14
const DAY_MS = 86_400_000
const ICON = 14

export interface RowContext {
  me: string | null
  activeTags?: readonly string[]
  activeTopics?: readonly string[]
  onTopic?: (topic: string) => void
  show?: (property: Property) => boolean
  watchPendingId?: string | null
  checked: ReadonlySet<string>
  onCheck: (row: ArtifactRowData, checked: boolean) => void
  detailsHref: (row: ArtifactRowData, hash?: string) => string
  onWatch: (row: ArtifactRowData) => void
  onCopyLink: (row: ArtifactRowData) => void
  onSetStatus: (row: ArtifactRowData, status: 'final' | 'draft') => void
  onTrash: (row: ArtifactRowData) => void
  onRestore: (row: ArtifactRowData) => void
  onShareApp?: (row: ArtifactRowData) => void
  canWebEdit?: (row: ArtifactRowData) => boolean
  onWebEdit?: (row: ArtifactRowData) => void
  onAddToSpace?: (rows: ArtifactRowData[]) => void
  spaceHref?: (id: string) => string
  currentSpace?: string
  onOpenSpace?: (id: string) => void
  modifierOpen?: boolean
  look?: boolean
  kinds?: boolean
  unpublished?: ReadonlySet<string>
  searchMode?: boolean
  pageLinks?: boolean
}

const PAGE_ID = /^[A-Za-z0-9_-]{1,128}$/

export function readerUrl(row: ArtifactRowData, pageLinks = false): string | null {
  if (row.status === 'trashed' || !row.url) return null
  const pageId = pageLinks ? row.best_section?.page_id : null
  if (pageId && PAGE_ID.test(pageId)) return `${row.url.replace(/\/+$/, '')}/pages/${pageId}`
  return row.url
}

function isPlainClick(event: MouseEvent<HTMLElement>): boolean {
  return !(event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || event.button !== 0)
}

export function toggleCheck(row: ArtifactRowData, ctx: RowContext) {
  ctx.onCheck(row, !ctx.checked.has(row.id))
}

type ModifierTarget = 'edit' | 'settings' | null

export function modifierTarget(
  row: ArtifactRowData,
  ctx: RowContext,
  event: Pick<MouseEvent, 'shiftKey' | 'altKey' | 'ctrlKey' | 'metaKey' | 'button'>,
): ModifierTarget {
  if (!ctx.modifierOpen || event.button !== 0 || event.ctrlKey || event.metaKey) return null
  if (event.altKey && !event.shiftKey) return 'settings'
  if (event.shiftKey && !event.altKey && ctx.canWebEdit?.(row) === true) return 'edit'
  return null
}

export function openByModifier(
  row: ArtifactRowData,
  ctx: RowContext,
  event: MouseEvent<HTMLElement>,
): boolean {
  const target = modifierTarget(row, ctx, event)
  if (!target) return false
  if (window.getSelection()?.isCollapsed === false) return false
  event.preventDefault()
  if (target === 'edit') ctx.onWebEdit?.(row)
  else window.location.assign(ctx.detailsHref(row))
  return true
}

function toggleWhileSelecting(row: ArtifactRowData, ctx: RowContext) {
  return (event: MouseEvent<HTMLAnchorElement>) => {
    if (openByModifier(row, ctx, event)) return
    if (ctx.checked.size === 0 || !isPlainClick(event)) return
    event.preventDefault()
    toggleCheck(row, ctx)
  }
}

export function isMine(row: ArtifactRowData, me: string | null): boolean {
  return me !== null && row.owner_user_id === me
}

export function dateText(iso: string | null | undefined, now = new Date(), relative = false) {
  const label = formatTimestamp(iso, relative ? { mode: 'relative', now } : { now })
  if (!label) return { label: '—', title: undefined }
  return { label, title: formatExact(iso) || undefined }
}

function expiresInDays(row: ArtifactRowData, now: Date): number | null {
  if (!row.expires_at) return null
  const at = new Date(row.expires_at).getTime()
  if (Number.isNaN(at)) return null
  return Math.ceil((at - now.getTime()) / DAY_MS)
}

function IconFlag({ tooltip, children }: { tooltip: string; children: ReactNode }) {
  return (
    <Tooltip tooltip={tooltip} triggerAsChild>
      <span
        className="tw:inline-flex tw:shrink-0 tw:items-center tw:gap-1 tw:text-xs"
        style={{ color: T.textMuted }}
        aria-label={tooltip}
        role="img"
      >
        {children}
      </span>
    </Tooltip>
  )
}

export function rowFlags(
  row: ArtifactRowData,
  me: string | null,
  now = new Date(),
  unpublished?: ReadonlySet<string>,
): ReactNode[] {
  const flags: ReactNode[] = []
  if (unpublished?.has(row.id)) flags.push(<StatusMark key="unpublished" tone="unpublished" />)
  const mine = isMine(row, me)
  if (row.new_for_me)
    flags.push(
      <Badge key="new" color="blue-inverse">
        New
      </Badge>,
    )
  const verifiable = row.verifiable_numbers ?? 0
  if (verifiable > 0)
    flags.push(
      <Badge key="report" color="gray-inverse">
        {`Report · ${verifiable} verifiable ${pluralWord(verifiable, 'number')}`}
      </Badge>,
    )
  if (row.data_mode && row.data_mode !== 'none')
    flags.push(
      <IconFlag key="live" tooltip="Live data">
        <Activity aria-hidden size={ICON} />
      </IconFlag>,
    )
  const comments = row.open_comments ?? 0
  if (comments > 0)
    flags.push(
      <IconFlag key="comments" tooltip={`${comments} open ${pluralWord(comments, 'comment')}`}>
        <MessageSquare aria-hidden size={ICON} />
        {comments}
      </IconFlag>,
    )
  if (row.app && visibleAsAdmin(row.app))
    flags.push(
      <IconFlag
        key="admin"
        tooltip="Visible as admin: nobody shared this app with you, you see it because you are an admin"
      >
        <Shield aria-hidden size={ICON} />
      </IconFlag>,
    )
  if (mine && row.has_password)
    flags.push(
      <IconFlag key="password" tooltip="Password protected">
        <Lock aria-hidden size={ICON} />
      </IconFlag>,
    )
  const days = mine ? expiresInDays(row, now) : null
  if (days !== null && days <= EXPIRY_WARNING_DAYS)
    flags.push(
      <StatusMark
        key="expiry"
        tone={days <= 0 ? 'stopped' : 'needs-you'}
        label={days <= 0 ? 'Link expired' : `Link expires in ${days} d`}
      />,
    )
  return flags
}

export function rowTags(
  row: ArtifactRowData,
  active: readonly string[] = [],
  source: 'mine' | 'public' = 'mine',
  onPick?: (tag: string) => void,
): ReactNode[] {
  const all = (source === 'public' ? row.all_topics : row.my_tags) ?? []
  const tags = [...all.filter((t) => active.includes(t)), ...all.filter((t) => !active.includes(t))]
  const out: ReactNode[] = tags.slice(0, 2).map((tag) => {
    const isActive = active.includes(tag)
    if (source === 'public')
      return (
        <TagChip
          key={`${source}:${tag}`}
          active={isActive}
          onSelect={onPick ? () => onPick(tag) : undefined}
          selectLabel={isActive ? `Remove tag filter ${tag}` : `Filter by tag ${tag}`}
        >
          {tag}
        </TagChip>
      )
    return (
      <TagChip
        key={`${source}:${tag}`}
        active={isActive}
        icon={<Lock aria-hidden />}
        title={`${tag}: my label, only you see it`}
      >
        {tag}
      </TagChip>
    )
  })
  if (tags.length > 2)
    out.push(
      <span
        key={`${source}-more`}
        className="tw:shrink-0 tw:whitespace-nowrap tw:text-xs"
        data-row-activate-ignore
        style={{ color: T.textMuted }}
        title={tags.slice(2).join(', ')}
      >
        +{tags.length - 2}
      </span>,
    )
  return out
}

export function statusMark(row: ArtifactRowData): { label: string } | null {
  if (row.app) {
    const mark = appStatus(row.app)
    return mark ? { label: mark.label } : null
  }
  if (row.status === 'final') return { label: 'Final' }
  if (row.status === 'trashed') return { label: 'In trash' }
  return null
}

function ArtifactState({ row }: { row: ArtifactRowData }) {
  if (row.status === 'trashed') return <StatusMark tone="stopped" label="In trash" />
  return row.status === 'final' ? <span>Final</span> : null
}

function KindMark({ row, size }: { row: ArtifactRowData; size: 18 | 24 | 28 | 32 }) {
  const kind = kindOf(row)
  return (
    <Tooltip tooltip={KIND_HINTS[kind]} triggerAsChild>
      <span className="tw:inline-flex tw:shrink-0" aria-label={kind} role="img">
        <KindTile kind={row.app ? 'app' : 'page'} size={size}>
          {kind === SPACE ? <FolderIcon aria-hidden size={size >= 28 ? 16 : 13} /> : undefined}
        </KindTile>
      </span>
    </Tooltip>
  )
}

export function spaceFacts(row: ArtifactRowData): string | null {
  if (row.is_space) return artifactCount(row.space_member_count ?? 0, row.space_locked_count ?? 0)
  return inSpaces(row)
}

export function inSpaces(row: ArtifactRowData): string | null {
  const spaces = row.spaces ?? []
  if (spaces.length === 0) return null
  if (spaces.length <= 2) return `In ${spaces.map((space) => space.title).join(' and ')}`
  return `In ${spaces[0]?.title} and ${spaces.length - 1} more spaces`
}

function AppStatus({ row }: { row: ArtifactRowData }) {
  const mark = row.app ? appStatus(row.app) : null
  return mark ? <StatusMark tone={mark.tone} label={mark.label} /> : null
}

function StatusCell({ row }: { row: ArtifactRowData }) {
  if (row.app) return <AppStatus row={row} />
  return (
    <span className="tw:whitespace-nowrap tw:text-sm" style={{ color: T.textMuted }}>
      <ArtifactState row={row} />
    </span>
  )
}

function TitleLine({
  row,
  ctx,
  actions,
  lead,
  wrap = false,
  showFlags = true,
}: {
  row: ArtifactRowData
  ctx: RowContext
  actions?: ReactNode
  lead?: ReactNode
  wrap?: boolean
  showFlags?: boolean
}) {
  const flags = showFlags ? rowFlags(row, ctx.me, undefined, ctx.unpublished) : []
  const inApp = row.is_space && ctx.spaceHref && ctx.onOpenSpace ? ctx.spaceHref(row.id) : null
  const opens = inApp ? null : readerUrl(row, ctx.pageLinks)
  const link = inApp
    ? {
        href: inApp,
        onClick: (event: MouseEvent<HTMLAnchorElement>) => {
          if (!isPlainClick(event)) return
          event.preventDefault()
          event.stopPropagation()
          if (ctx.checked.size > 0) toggleCheck(row, ctx)
          else ctx.onOpenSpace?.(row.id)
        },
      }
    : opens
      ? {
          href: opens,
          target: '_blank',
          rel: 'noopener noreferrer',
          onClick: toggleWhileSelecting(row, ctx),
        }
      : {
          href: ctx.detailsHref(row),
          onClick: (event: MouseEvent<HTMLAnchorElement>) => {
            if (openByModifier(row, ctx, event)) return
            if (!isPlainClick(event)) return
            if (ctx.checked.size > 0) {
              event.preventDefault()
              toggleCheck(row, ctx)
            }
          },
        }
  return (
    <div className="tw:flex tw:min-w-0 tw:items-center tw:gap-2">
      {lead}
      <a
        {...link}
        data-row-title={row.id}
        data-card-title=""
        className={`${wrap ? 'tw:line-clamp-2' : ctx.look ? 'tw:max-w-full tw:shrink tw:truncate' : 'tw:max-w-full tw:shrink-0 tw:truncate'} tw:relative tw:rounded tw:text-sm tw:font-semibold tw:focus-visible:outline-none tw:focus-visible:ring-2 tw:focus-visible:ring-ring/50`}
        style={{
          textDecoration: 'none',
          ...(row.app && isUnpublished(row.app) ? { color: T.textSecondary } : {}),
        }}
        title={row.title || undefined}
      >
        {row.title || 'Untitled artifact'}
        {opens && <span className="tw:sr-only"> (opens in a new tab)</span>}
      </a>

      {flags.length > 0 && (
        <span className="tw:flex tw:h-5 tw:min-w-0 tw:flex-wrap tw:items-center tw:gap-x-2 tw:gap-y-2 tw:overflow-hidden">
          <span aria-hidden className="tw:h-5 tw:w-0" />
          {flags}
        </span>
      )}
      {actions && <span className="tw:ml-auto tw:shrink-0">{actions}</span>}
    </div>
  )
}

function withoutParent(heading: string, parent: string): string {
  if (!parent) return heading
  if (heading === parent) return ''
  return heading.startsWith(`${parent} > `) ? heading.slice(parent.length + 3) : heading
}

function sectionLine(row: ArtifactRowData): string | null {
  const section = row.best_section
  if (!section) return null
  const page = section.page_id ? (section.page_title?.trim() ?? '') : ''
  const title = row.title?.trim() ?? ''
  const heading = withoutParent(withoutParent(section.heading.trim(), title), page)
  const line = [page, heading].filter(Boolean).join(' · ')
  return line || null
}

function SummaryLine({
  row,
  summary = true,
  search = false,
  compact = false,
  withFacts = true,
  spaces = true,
}: {
  row: ArtifactRowData
  summary?: boolean
  search?: boolean
  compact?: boolean
  withFacts?: boolean
  spaces?: boolean
}) {
  const facts = !withFacts ? null : row.is_space ? spaceFacts(row) : spaces ? inSpaces(row) : null
  const clamp = search ? 'tw:line-clamp-2' : 'tw:line-clamp-1'
  const matched = summary && search ? sectionLine(row) : null
  const body = !summary ? null : row.search_snippet ? (
    <Snippet html={row.search_snippet} />
  ) : row.head_summary && !matched ? (
    row.head_summary
  ) : null
  const text =
    facts || body ? (
      <span
        className={`${clamp} ${compact ? 'artifact-card__facts' : 'tw:text-sm'}`}
        title={!row.search_snippet && body ? (row.head_summary ?? undefined) : undefined}
        style={{ color: T.textSecondary }}
      >
        {facts && <span style={{ color: T.textMuted }}>{facts}</span>}
        {facts && body ? ' · ' : null}
        {body}
      </span>
    ) : null
  if (!matched) return text
  return (
    <span className="tw:flex tw:min-w-0 tw:flex-col">
      <span
        className="tw:line-clamp-1 tw:text-xs"
        title={matched}
        style={{ color: T.textMuted }}
        data-matched-section=""
      >
        {matched}
      </span>
      {text}
    </span>
  )
}

interface ChipGroup {
  key: string
  chips: ReactNode[]
}

function ChipLine({
  row,
  groups,
  summary,
  text = true,
  search = false,
  spaces = true,
}: {
  row: ArtifactRowData
  groups: ChipGroup[]
  summary: boolean
  text?: boolean
  search?: boolean
  spaces?: boolean
}) {
  if (groups.length === 0 && !summary) return null
  return (
    <div className="tw:flex tw:min-w-0 tw:items-center tw:gap-2">
      {groups.length > 0 && (
        <span className="tw:flex tw:min-w-0 tw:flex-wrap tw:items-center tw:gap-x-2 tw:gap-y-1">
          {groups.map((group) => (
            <span key={group.key} className="tw:flex tw:min-w-0 tw:items-center tw:gap-1.5">
              {group.chips}
            </span>
          ))}
        </span>
      )}
      {summary && (
        <span className="tw:min-w-0 tw:flex-1">
          <SummaryLine row={row} summary={text} search={search} spaces={spaces} />
        </span>
      )}
    </div>
  )
}

function chipGroups(row: ArtifactRowData, ctx: RowContext): ChipGroup[] {
  return [
    {
      key: 'public',
      chips: seen(ctx, 'topics') ? rowTags(row, ctx.activeTopics, 'public', ctx.onTopic) : [],
    },
    { key: 'mine', chips: seen(ctx, 'tags') ? rowTags(row, ctx.activeTags) : [] },
  ].filter((group) => group.chips.length > 0)
}

function NameCell({ row, ctx }: { row: ArtifactRowData; ctx: RowContext }) {
  const groups = chipGroups(row, ctx)
  const summary =
    (seen(ctx, 'summary') &&
      Boolean(row.search_snippet || row.head_summary || (ctx.searchMode && row.best_section))) ||
    Boolean(row.is_space ? spaceFacts(row) : seen(ctx, 'spaces') && inSpaces(row))
  const text = (
    <>
      <TitleLine row={row} ctx={ctx} showFlags={seen(ctx, 'marks')} />
      <ChipLine
        row={row}
        groups={groups}
        summary={summary}
        text={seen(ctx, 'summary')}
        search={ctx.searchMode === true}
        spaces={seen(ctx, 'spaces')}
      />
    </>
  )
  if (!ctx.kinds)
    return (
      <div className="tw:flex tw:w-0 tw:flex-col tw:gap-0.5" style={{ minWidth: '100%' }}>
        {text}
      </div>
    )
  return (
    <div className="tw:flex tw:w-0 tw:items-center tw:gap-3" style={{ minWidth: '100%' }}>
      <KindMark row={row} size={summary || groups.length > 0 ? 32 : 28} />
      <div className="tw:flex tw:min-w-0 tw:flex-1 tw:flex-col tw:gap-0.5">{text}</div>
    </div>
  )
}

export function ownerName(row: ArtifactRowData, me: string | null, readable = false): string {
  if (isMine(row, me)) return 'You'
  if (!readable) return row.owner_name || row.owner_email || 'Someone'
  return row.owner_name || (row.owner_email ? readableName(row.owner_email) : 'Someone')
}

export function agentOwner(row: ArtifactRowData, me: string | null, readable = false): string {
  return isMine(row, me) ? 'your agent' : `${ownerName(row, me, readable)}’s agent`
}

function MadeByCell({ row, me }: { row: ArtifactRowData; me: string | null }) {
  const lookNext = useLookNext()
  const owner = ownerName(row, me, lookNext)
  if (!row.created_by_agent_name && !lookNext)
    return (
      <span className="tw:truncate tw:text-sm" title={owner}>
        {owner}
      </span>
    )
  if (!row.created_by_agent_name)
    return (
      <span className="tw:block tw:truncate tw:text-sm" title={owner}>
        {owner}
      </span>
    )
  return (
    <div className="tw:flex tw:min-w-0 tw:flex-col">
      <span className="tw:flex tw:min-w-0 tw:items-center tw:gap-1.5 tw:text-sm">
        <Bot aria-hidden size={ICON} style={{ color: T.agentInk, flexShrink: 0 }} />
        <span className="tw:truncate" title={row.created_by_agent_name}>
          {row.created_by_agent_name}
        </span>
      </span>
      <span className="tw:truncate tw:text-xs" style={{ color: T.textMuted }}>
        {owner === 'You' ? 'Your agent' : `${owner}’s agent`}
      </span>
    </div>
  )
}

export function publicLinksOn(row: Pick<ArtifactRowData, 'capabilities'>): boolean {
  return row.capabilities?.public_links !== false
}

export const ACCESS_ICON = {
  only_owner: Lock,
  selected: Users,
  everyone: Building2,
  public: Globe,
} as const

const ACCESS_SHORT = {
  only_owner: 'Private',
  selected: 'Selected',
  everyone: 'Everyone',
  public: 'Public link',
} as const

export function accessHint(row: ArtifactRowData, me: string | null): string {
  const hint = grantHint(row, me)
  return row.visibility === 'public' && !publicLinksOn(row)
    ? `Public links are turned off on this instance. ${hint}`
    : hint
}

function grantHint(row: ArtifactRowData, me: string | null): string {
  const label = row.access_label
  if (label === 'only_owner')
    return isMine(row, me) ? 'Only you can open it' : 'Only the owner can open it'
  if (label === 'selected') return 'Only the people and groups it is shared with can open it'
  if (label === 'everyone') return 'Everyone signed in can open it'
  if (label === 'public') return 'Anyone with the link can open it'
  return 'Who can open it is not known'
}

export function accessShort(row: Pick<ArtifactRowData, 'access_label'>): string | undefined {
  return row.access_label ? ACCESS_SHORT[row.access_label] : undefined
}

function AccessCell({ row, me }: { row: ArtifactRowData; me: string | null }) {
  if (row.app && !row.access_label) return null
  const label = accessHint(row, me)
  const effective = row.access_label
  const Icon = effective ? ACCESS_ICON[effective] : undefined
  const short = accessShort(row) ?? '—'
  const isPublic = effective === 'public'
  return (
    <Tooltip tooltip={label} triggerAsChild>
      <span
        className="tw:flex tw:items-center tw:gap-1.5 tw:whitespace-nowrap tw:text-sm"
        style={isPublic ? { color: T.warnInk } : undefined}
      >
        {Icon && <Icon aria-hidden size={ICON} style={{ flexShrink: 0 }} />}
        {short}
      </span>
    </Tooltip>
  )
}

export function opensText(row: Pick<ArtifactRowData, 'opens_total' | 'opens_unique'>): {
  label: string
  people?: string
  title: string
} {
  if (row.opens_total === null || row.opens_total === undefined)
    return {
      label: '—',
      title: 'Opens are not counted for this item, or only its owner and managers can see them',
    }
  const n = row.opens_total
  const u = row.opens_unique ?? 0
  const people = pluralize(u, 'person', 'people')
  return {
    label: pluralize(n, 'open'),
    people: u > 0 ? people : n > 0 ? 'anonymous only' : undefined,
    title: `${pluralize(n, 'open')} in total, anonymous readers of a public link included; ${u} distinct signed-in ${pluralWord(u, 'person', 'people')}`,
  }
}

function OpensCell({ row }: { row: ArtifactRowData }) {
  const { label, people, title } = opensText(row)
  return (
    <span className="tw:flex tw:flex-col tw:text-sm tw:leading-tight" title={title}>
      <span
        className="tw:whitespace-nowrap tw:tabular-nums"
        style={{ color: row.opens_total ? T.text : T.textMuted }}
      >
        {label}
      </span>
      {people && (
        <span className="tw:whitespace-nowrap tw:text-xs" style={{ color: T.textMuted }}>
          {people}
        </span>
      )}
    </span>
  )
}

function seen(ctx: RowContext, property: Property): boolean {
  return ctx.show ? ctx.show(property) : true
}

function EditedCell({
  row,
  at = row.effective_updated_at ?? row.updated_at,
}: {
  row: ArtifactRowData
  at?: string | null
}) {
  const lookNext = useLookNext()
  const { label, title } = dateText(at, undefined, lookNext)
  return (
    <span
      className={lookNext ? 'tw:block tw:truncate tw:text-sm' : 'tw:whitespace-nowrap tw:text-sm'}
      title={title}
      style={{ color: T.textSecondary }}
    >
      {label}
    </span>
  )
}

export function WatchButton({ row, ctx }: { row: ArtifactRowData; ctx: RowContext }) {
  if (row.status === 'trashed' || row.app) return null
  const watching = row.i_watch === true
  const title = row.title || 'Untitled artifact'
  return (
    <Tooltip tooltip={watching ? 'Watching. Select to stop.' : 'Watch'} triggerAsChild>
      <Toggle
        size="small"
        variant="ghost"
        aria-label={`Watch ${title}`}
        pressed={watching}
        disabled={ctx.watchPendingId === row.id}
        onPressedChange={() => ctx.onWatch(row)}
        icon={<Eye aria-hidden size={16} />}
        style={watching ? undefined : { color: T.textMuted }}
      />
    </Tooltip>
  )
}

export function RowMenu({ row, ctx }: { row: ArtifactRowData; ctx: RowContext }) {
  const app = row.app
  const title = row.title || 'Untitled artifact'
  const canEdit = row.capabilities?.edit === true
  const trashed = row.status === 'trashed'
  return (
    <DropdownMenu>
      <DropdownMenu.Trigger asChild>
        <Button type="button" variant="invisible" size="small" aria-label={`Actions for ${title}`}>
          <EllipsisIcon aria-hidden size={16} />
        </Button>
      </DropdownMenu.Trigger>
      <DropdownMenu.Content align="end" data-row-activate-ignore>
        {row.url && !trashed && (
          <DropdownMenu.Item asChild>
            <AppLink href={row.url} external>
              {app ? 'Open app' : row.is_space ? 'Open space page in new tab' : 'Open in new tab'}
            </AppLink>
          </DropdownMenu.Item>
        )}
        {ctx.canWebEdit?.(row) === true && (
          <DropdownMenu.Item
            onSelect={() => ctx.onWebEdit?.(row)}
            title="Shift+click on the artifact opens the editor"
          >
            Edit
          </DropdownMenu.Item>
        )}
        <DropdownMenu.Item asChild>
          <AppLink
            href={ctx.detailsHref(row)}
            title={ctx.modifierOpen ? 'Alt+click on the artifact opens this' : undefined}
          >
            {(app ? app.can_edit : canEdit) ? 'Open settings' : 'Open details'}
          </AppLink>
        </DropdownMenu.Item>
        {(app || row.url) && !trashed && (
          <DropdownMenu.Item onSelect={() => ctx.onCopyLink(app ? { ...row, url: app.url } : row)}>
            Copy link
          </DropdownMenu.Item>
        )}
        {!trashed && (!app || row.my_tags != null) && (
          <DropdownMenu.Item asChild>
            <AppLink href={ctx.detailsHref(row, app ? 'labels' : 'pd-tags')}>
              Edit my labels…
            </AppLink>
          </DropdownMenu.Item>
        )}
        {!trashed && !app && ctx.onAddToSpace && (
          <DropdownMenu.Item onSelect={() => ctx.onAddToSpace?.([row])}>
            Add to space…
          </DropdownMenu.Item>
        )}
        {row.capabilities?.share === true &&
          !trashed &&
          (app && ctx.onShareApp ? (
            <DropdownMenu.Item onSelect={() => ctx.onShareApp?.(row)}>Share…</DropdownMenu.Item>
          ) : (
            <DropdownMenu.Item asChild>
              <AppLink href={ctx.detailsHref(row, 'share')}>Share…</AppLink>
            </DropdownMenu.Item>
          ))}
        {canEdit && !trashed && (
          <>
            <DropdownMenu.Separator />
            <DropdownMenu.Item
              onSelect={() => ctx.onSetStatus(row, row.status === 'final' ? 'draft' : 'final')}
            >
              {row.status === 'final' ? 'Reopen as draft' : 'Mark as final'}
            </DropdownMenu.Item>
          </>
        )}
        {canEdit && !trashed && (
          <DropdownMenu.Item onSelect={() => ctx.onTrash(row)}>Move to trash</DropdownMenu.Item>
        )}
        {(app ? app.can_edit : canEdit) && trashed && (
          <DropdownMenu.Item onSelect={() => ctx.onRestore(row)}>Restore</DropdownMenu.Item>
        )}
      </DropdownMenu.Content>
    </DropdownMenu>
  )
}

function SelectCell({ row, ctx }: { row: ArtifactRowData; ctx: RowContext }) {
  return (
    <span data-row-activate-ignore className="tw:flex tw:items-center">
      <Checkbox
        aria-label={`Select ${row.title || 'Untitled artifact'}`}
        checked={ctx.checked.has(row.id)}
        onCheckedChange={(checked) => ctx.onCheck(row, checked === true)}
      />
    </span>
  )
}

function PreviewLink({
  row,
  ctx,
  preview,
  className,
}: {
  row: ArtifactRowData
  ctx: RowContext
  preview: ReactNode
  className?: string
}) {
  const opens = readerUrl(row, ctx.pageLinks)
  if (!opens) return <>{preview}</>
  return (
    <AppLink
      href={opens}
      external
      externalMark={false}
      tabIndex={-1}
      aria-hidden
      data-row-actions
      onClick={toggleWhileSelecting(row, ctx)}
      className={className}
    >
      {preview}
    </AppLink>
  )
}

const NO_HOVER =
  typeof window !== 'undefined' && window.matchMedia?.('(hover: none)').matches === true

function ClassicGridPreview({
  row,
  ctx,
  preview,
}: {
  row: ArtifactRowData
  ctx: RowContext
  preview: ReactNode
}) {
  const [near, setNear] = useState(false)
  const shown = NO_HOVER || near || ctx.checked.size > 0
  return (
    <div
      className="tw:relative tw:mb-2"
      onMouseEnter={() => setNear(true)}
      onMouseLeave={() => setNear(false)}
      onFocus={() => setNear(true)}
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setNear(false)
      }}
    >
      <PreviewLink row={row} ctx={ctx} preview={preview} className="tw:block" />
      <span
        className="tw:absolute tw:rounded-md"
        style={{
          top: 'var(--space-2)',
          left: 'var(--space-2)',
          padding: 4,
          background: T.surface,
          boxShadow: `0 0 0 1px ${T.border}`,
          opacity: shown ? 1 : 0,
          transition: 'opacity 120ms',
        }}
      >
        <SelectCell row={row} ctx={ctx} />
      </span>
    </div>
  )
}

function GridPreview({
  row,
  ctx,
  preview,
  where,
}: {
  row: ArtifactRowData
  ctx: RowContext
  preview: ReactNode
  where?: ReactNode
}) {
  return (
    <div className="artifact-card__media">
      <PreviewLink row={row} ctx={ctx} preview={preview} />
      {where}
      <span className="artifact-card__select card-control card-control--select">
        <SelectCell row={row} ctx={ctx} />
      </span>
      <span className="artifact-card__actions card-control" data-row-actions>
        <WatchButton row={row} ctx={ctx} />
        <RowMenu row={row} ctx={ctx} />
      </span>
    </div>
  )
}

export interface SelectAll {
  checked: boolean | 'indeterminate'
  onChange: (checked: boolean) => void
}

export function columns(
  ctx: RowContext,
  compact = false,
  selectAll?: SelectAll,
): Column<ArtifactRowData>[] {
  const all: Column<ArtifactRowData>[] = [
    {
      id: 'select',
      header: selectAll ? (
        <span className="tw:flex tw:items-center">
          <Checkbox
            aria-label="Select all shown"
            checked={selectAll.checked}
            onCheckedChange={(checked) => selectAll.onChange(checked === true)}
          />
        </span>
      ) : (
        <span className="tw:sr-only">Select</span>
      ),
      cell: (row) => <SelectCell row={row} ctx={ctx} />,
      col: { width: '40px' },
    },
    {
      id: 'status',
      header: 'Status',
      cell: (row) => <StatusCell row={row} />,
      col: { width: '92px' },
    },
    { id: 'name', header: 'Name', cell: (row) => <NameCell row={row} ctx={ctx} /> },
    {
      id: 'made_by',
      header: 'Made by',
      cell: (row) => <MadeByCell row={row} me={ctx.me} />,
      col: { width: '164px' },
    },
    {
      id: 'access',
      header: 'Access',
      cell: (row) => <AccessCell row={row} me={ctx.me} />,
      col: { width: '136px' },
    },
    {
      id: 'created',
      header: 'Created',
      cell: (row) => <EditedCell row={row} at={row.effective_created_at ?? row.created_at} />,
      col: { width: ctx.look ? '144px' : '96px' },
    },
    {
      id: 'opens',
      header: 'Opens',
      cell: (row) => <OpensCell row={row} />,
      col: { width: '100px' },
    },
    {
      id: 'edited',
      header: 'Edited',
      cell: (row) => <EditedCell row={row} />,
      col: { width: ctx.look ? '144px' : '96px' },
    },
    {
      id: 'actions',
      header: <span className="tw:sr-only">Actions</span>,
      cell: (row) => (
        <span className="tw:flex tw:items-center tw:justify-end">
          <WatchButton row={row} ctx={ctx} />
          <RowMenu row={row} ctx={ctx} />
        </span>
      ),
      col: { width: '84px' },
    },
  ]
  const optional = new Set<string>(['status', 'made_by', 'access', 'created', 'opens', 'edited'])
  const wanted = all.filter((c) => !optional.has(c.id) || seen(ctx, c.id as Property))
  return compact ? wanted.filter((c) => c.id !== 'access') : wanted
}

function cardStatus(row: ArtifactRowData): ReactNode {
  if (row.app) {
    if (!row.app.trashed_at && isUnpublished(row.app)) {
      return <span className="artifact-card__warn">{NOT_PUBLISHED}</span>
    }
    const mark = appStatus(row.app)
    return mark ? <StatusMark tone={mark.tone} label={mark.label} /> : null
  }
  if (row.status === 'trashed') return <StatusMark tone="stopped" label="In trash" />
  if (row.status === 'final') return null
  return <span className="artifact-card__warn">{STATUS_WORDS.draft}</span>
}

function cardParts(row: ArtifactRowData, ctx: RowContext): { key: string; node: ReactNode }[] {
  const edited = dateText(row.effective_updated_at ?? row.updated_at, undefined, true)
  const owner = ownerName(row, ctx.me, true)
  const status = seen(ctx, 'status') && !row.is_space ? cardStatus(row) : null
  return [
    ...(seen(ctx, 'made_by')
      ? [
          {
            key: 'owner',
            node: (
              <span className="artifact-card__owner" title={owner}>
                <PersonAvatar
                  aria-hidden
                  user={{ name: row.owner_name || owner, email: row.owner_email ?? undefined }}
                  size={18}
                />
                <span>{owner}</span>
              </span>
            ),
          },
        ]
      : []),
    ...(seen(ctx, 'edited')
      ? [
          {
            key: 'edited',
            node: <span title={edited.title}>{`Edited ${edited.label.toLowerCase()}`}</span>,
          },
        ]
      : []),
    ...(status ? [{ key: 'status', node: status }] : []),
  ]
}

type PeekRow = { key: string; label: string; value: ReactNode }

function tagCount(row: ArtifactRowData, ctx: RowContext): number {
  return (
    (seen(ctx, 'topics') ? (row.all_topics ?? []).length : 0) +
    (seen(ctx, 'tags') ? (row.my_tags ?? []).length : 0)
  )
}

function peekRows(row: ArtifactRowData, ctx: RowContext): PeekRow[] {
  const spaces = row.spaces ?? []
  const access =
    seen(ctx, 'access') && row.access_label !== 'everyone' ? accessShort(row) : undefined
  const pathShown = seen(ctx, 'spaces')
  const others = pathShown ? spaces.filter((space) => space.id !== ctx.currentSpace).slice(1) : []
  const createdAt = row.effective_created_at ?? row.created_at
  return [
    ...(seen(ctx, 'created')
      ? [
          {
            key: 'created',
            label: 'Created',
            value: (
              <span title={formatExact(createdAt) || undefined}>
                {formatTimestamp(createdAt, { mode: 'absolute', dateOnly: true })}
              </span>
            ),
          },
        ]
      : []),
    ...(seen(ctx, 'opens') && row.opens_total !== null && row.opens_total !== undefined
      ? [{ key: 'opens', label: 'Opens', value: opensText(row).label }]
      : []),
    ...(access ? [{ key: 'access', label: 'Access', value: access }] : []),
    ...(others.length > 0
      ? [
          {
            key: 'spaces',
            label: 'Also in',
            value: (
              <span className="card-drawer__links">
                {others.map((space, index) => (
                  <Fragment key={space.id}>
                    {index > 0 && ', '}
                    <AppLink
                      href={
                        ctx.spaceHref?.(space.id) ??
                        ctx.detailsHref({ ...row, id: space.id, app: undefined, is_space: true })
                      }
                      onClick={(event: MouseEvent<HTMLElement>) => {
                        if (!ctx.onOpenSpace || !isPlainClick(event)) return
                        event.preventDefault()
                        ctx.onOpenSpace(space.id)
                      }}
                    >
                      {space.title}
                    </AppLink>
                  </Fragment>
                ))}
              </span>
            ),
          },
        ]
      : []),
    ...(tagCount(row, ctx) > 2
      ? [
          {
            key: 'more-tags',
            label: 'More tags',
            value: <CardTags row={row} ctx={ctx} skip={2} limit={Infinity} bare />,
          },
        ]
      : []),
  ]
}

function DetailsToggle({
  count,
  open,
  controls,
  name,
  onToggle,
  buttonRef,
}: {
  count: number
  open: boolean
  controls: string
  name: string
  onToggle: () => void
  buttonRef: Ref<HTMLButtonElement>
}) {
  return (
    <button
      ref={buttonRef}
      type="button"
      className="card-details__toggle"
      data-row-activate-ignore
      aria-expanded={open}
      aria-controls={controls}
      aria-label={`${count} more details about ${name}`}
      onClick={(event) => {
        event.stopPropagation()
        onToggle()
      }}
    >
      {`${count} more`}
    </button>
  )
}

function CardMarks({ row, ctx }: { row: ArtifactRowData; ctx: RowContext }) {
  const flags = seen(ctx, 'marks') ? rowFlags(row, ctx.me, undefined, ctx.unpublished) : []
  if (flags.length === 0) return null
  return (
    <span className="card-layer">
      <span className="card-overlay">{flags}</span>
    </span>
  )
}

function CardDrawer({
  id,
  row,
  ctx,
  open,
}: {
  id: string
  row: ArtifactRowData
  ctx: RowContext
  open: boolean
}) {
  const rows = peekRows(row, ctx)
  if (rows.length === 0) return null
  return (
    <span
      id={id}
      className="card-drawer"
      data-open={open ? '' : undefined}
      data-row-activate-ignore
      role="group"
      aria-label={`Details of ${row.title || 'Untitled artifact'}`}
      onClick={(event) => event.stopPropagation()}
    >
      <dl className="card-drawer__list">
        {rows.map((item) => (
          <Fragment key={item.key}>
            <dt>{item.label}</dt>
            <dd>{item.value}</dd>
          </Fragment>
        ))}
      </dl>
    </span>
  )
}

function useCardDetails(row: ArtifactRowData, ctx: RowContext) {
  const [open, setOpen] = useState(false)
  const button = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    if (!open) return
    const card = button.current?.closest('.index-card')
    if (!card) return
    const onPointer = (event: PointerEvent) => {
      if (!card.contains(event.target as Node)) setOpen(false)
    }
    const onKey = (event: KeyboardEvent) => {
      if (event.key !== 'Escape') return
      setOpen(false)
      button.current?.focus()
    }
    const onFocus = (event: FocusEvent) => {
      const next = event.relatedTarget as Node | null
      if (next && !card.contains(next)) setOpen(false)
    }
    document.addEventListener('pointerdown', onPointer)
    card.addEventListener('keydown', onKey as EventListener)
    card.addEventListener('focusout', onFocus as EventListener)
    return () => {
      document.removeEventListener('pointerdown', onPointer)
      card.removeEventListener('keydown', onKey as EventListener)
      card.removeEventListener('focusout', onFocus as EventListener)
    }
  }, [open])
  const id = `card-details-${row.id}`
  const count = peekRows(row, ctx).length
  const name = row.title || 'Untitled artifact'
  return {
    show: () => setOpen(true),
    layer: <CardMarks row={row} ctx={ctx} />,
    drawer: <CardDrawer id={id} row={row} ctx={ctx} open={open} />,
    toggle:
      count > 0 ? (
        <DetailsToggle
          count={count}
          open={open}
          controls={id}
          name={name}
          onToggle={() => setOpen((value) => !value)}
          buttonRef={button}
        />
      ) : undefined,
  }
}

function CardTagLine({
  row,
  ctx,
  onMore,
}: {
  row: ArtifactRowData
  ctx: RowContext
  onMore?: () => void
}) {
  if (!seen(ctx, 'topics') && !seen(ctx, 'tags')) return null
  return (
    <span className="card-tagline">
      <CardTags row={row} ctx={ctx} onMore={onMore} />
    </span>
  )
}

function SpacePath({
  row,
  ctx,
  onMore,
}: {
  row: ArtifactRowData
  ctx: RowContext
  onMore?: () => void
}) {
  if (!seen(ctx, 'spaces')) return null
  const spaces = (row.spaces ?? []).filter((space) => space.id !== ctx.currentSpace)
  const first = spaces[0]
  if (!first) return null
  return (
    <span className="card-path">
      {first && (
        <>
          <FolderIcon aria-hidden size={13} className="card-path__icon" />
          <AppLink
            href={
              ctx.spaceHref?.(first.id) ??
              ctx.detailsHref({ ...row, id: first.id, app: undefined, is_space: true })
            }
            className="card-path__link"
            data-row-activate-ignore
            onClick={(event: MouseEvent<HTMLElement>) => {
              event.stopPropagation()
              if (!ctx.onOpenSpace || !isPlainClick(event)) return
              event.preventDefault()
              ctx.onOpenSpace(first.id)
            }}
          >
            {ctx.currentSpace ? (
              `Also in ${first.title}`
            ) : (
              <>
                <span className="tw:sr-only">In space </span>
                {first.title}
              </>
            )}
          </AppLink>
          {spaces.length > 1 && (
            <MoreCount
              count={spaces.length - 1}
              names={spaces.slice(1).map((space) => space.title)}
              noun="spaces"
              onMore={onMore}
            />
          )}
        </>
      )}
    </span>
  )
}

function CardMeta({
  parts,
  after,
}: {
  parts: { key: string; node: ReactNode }[]
  after?: ReactNode
}) {
  return (
    <span className="artifact-card__meta">
      {parts.map((part, i) => (
        <span key={part.key} className="artifact-card__part">
          {i > 0 && (
            <span aria-hidden className="artifact-card__dot">
              ·
            </span>
          )}
          {part.node}
        </span>
      ))}
      {after && (
        <span className="artifact-card__part">
          {parts.length > 0 && (
            <span aria-hidden className="artifact-card__dot">
              ·
            </span>
          )}
          {after}
        </span>
      )}
    </span>
  )
}

function folderLabel(row: ArtifactRowData): string {
  const count = row.space_member_count ?? 0
  if (count === 0) return 'Empty'
  return pluralize(count, 'artifact')
}

function SearchSnippet({ row, ctx }: { row: ArtifactRowData; ctx: RowContext }) {
  if (ctx.searchMode !== true || !row.search_snippet) return null
  return <SummaryLine row={row} summary search compact withFacts={false} />
}

function SpaceCard({ row, ctx }: { row: ArtifactRowData; ctx: RowContext }) {
  const details = useCardDetails(row, ctx)
  return (
    <SpaceFolderCard
      seed={row.id}
      titles={row.space_preview ?? []}
      cover={coverImageUrl(row)}
      label={folderLabel(row)}
      overlay={details.layer}
      drawer={details.drawer}
      selecting={ctx.checked.size > 0}
      checked={ctx.checked.has(row.id)}
      select={<SelectCell row={row} ctx={ctx} />}
      actions={
        <>
          <WatchButton row={row} ctx={ctx} />
          <RowMenu row={row} ctx={ctx} />
        </>
      }
    >
      <span
        className="card-stack"
        data-path-slot={seen(ctx, 'spaces') ? '' : undefined}
        data-tag-slot={seen(ctx, 'topics') || seen(ctx, 'tags') ? '' : undefined}
      >
        <TitleLine
          row={row}
          ctx={ctx}
          lead={<span className="tw:sr-only">Space:</span>}
          showFlags={false}
        />
        <SpacePath row={row} ctx={ctx} onMore={details.show} />
        <CardTagLine row={row} ctx={ctx} onMore={details.show} />
        <CardMeta parts={cardParts(row, ctx)} after={details.toggle} />
      </span>
      <SearchSnippet row={row} ctx={ctx} />
      {(row.space_preview ?? []).length > 0 && (
        <span className="tw:sr-only">{`Contains ${(row.space_preview ?? []).join(', ')}`}</span>
      )}
    </SpaceFolderCard>
  )
}

function CardTags({
  row,
  ctx,
  limit = 2,
  skip = 0,
  bare = false,
  onMore,
}: {
  row: ArtifactRowData
  ctx: RowContext
  limit?: number
  skip?: number
  bare?: boolean
  onMore?: () => void
}) {
  const first = (tags: readonly string[], active: readonly string[] = []) => [
    ...tags.filter((t) => active.includes(t)),
    ...tags.filter((t) => !active.includes(t)),
  ]
  const all = [
    ...(seen(ctx, 'topics') ? first(row.all_topics ?? [], ctx.activeTopics) : []).map((tag) => ({
      tag,
      mine: false,
      active: (ctx.activeTopics ?? []).includes(tag),
    })),
    ...(seen(ctx, 'tags') ? first(row.my_tags ?? [], ctx.activeTags) : []).map((tag) => ({
      tag,
      mine: true,
      active: (ctx.activeTags ?? []).includes(tag),
    })),
  ]
  const items = all.slice(skip)
  if (items.length === 0) return null
  const shown = items.slice(0, limit)
  const rest = items.slice(limit)
  return (
    <span className={bare ? 'card-tags card-tags--bare' : 'card-tags'}>
      {!bare && <TagIcon aria-hidden size={13} className="card-tags__icon" />}
      <span className="card-tags__list">
        {shown.map((item, i) => (
          <Fragment key={`${item.mine ? 'mine' : 'public'}:${item.tag}`}>
            {i > 0 && ', '}
            {!item.mine && ctx.onTopic ? (
              <button
                type="button"
                className="card-tags__tag"
                data-active={item.active ? '' : undefined}
                data-row-activate-ignore
                aria-pressed={item.active}
                aria-label={
                  item.active ? `Remove tag filter ${item.tag}` : `Filter by tag ${item.tag}`
                }
                title={item.active ? `Remove tag filter ${item.tag}` : `Filter by tag ${item.tag}`}
                onClick={(event) => {
                  event.stopPropagation()
                  ctx.onTopic?.(item.tag)
                }}
              >
                {item.tag}
              </button>
            ) : (
              <span
                className="card-tags__tag"
                data-active={item.active ? '' : undefined}
                title={item.mine ? `${item.tag}: my label, only you see it` : undefined}
              >
                {item.mine && <Lock aria-hidden size={11} className="card-tags__lock" />}
                {item.tag}
              </span>
            )}
          </Fragment>
        ))}
      </span>
      {rest.length > 0 && (
        <MoreCount
          count={rest.length}
          names={rest.map((item) => item.tag)}
          noun="tags"
          onMore={onMore}
        />
      )}
    </span>
  )
}

function MoreCount({
  count,
  names,
  noun,
  onMore,
}: {
  count: number
  names: string[]
  noun: string
  onMore?: () => void
}) {
  if (!onMore)
    return (
      <span className="card-more" data-row-activate-ignore title={names.join(', ')}>
        {`+${count}`}
      </span>
    )
  return (
    <button
      type="button"
      className="card-more"
      data-row-activate-ignore
      title={names.join(', ')}
      aria-label={`Show ${count} more ${noun}: ${names.join(', ')}`}
      onClick={(event) => {
        event.stopPropagation()
        onMore()
      }}
    >
      {`+${count}`}
    </button>
  )
}

function CoverCard({
  row,
  ctx,
  preview,
}: {
  row: ArtifactRowData
  ctx: RowContext
  preview: ReactNode
}) {
  const parts = cardParts(row, ctx)
  const details = useCardDetails(row, ctx)
  return (
    <div
      className="artifact-card"
      data-selecting={ctx.checked.size > 0 ? '' : undefined}
      data-checked={ctx.checked.has(row.id) ? '' : undefined}
    >
      <div className="artifact-card__body">
        <span
          className="card-stack"
          data-path-slot={seen(ctx, 'spaces') ? '' : undefined}
          data-tag-slot={seen(ctx, 'topics') || seen(ctx, 'tags') ? '' : undefined}
        >
          <TitleLine
            row={row}
            ctx={ctx}
            lead={<span className="tw:sr-only">{`${kindOf(row)}:`}</span>}
            showFlags={false}
          />
          <SpacePath row={row} ctx={ctx} onMore={details.show} />
          <CardTagLine row={row} ctx={ctx} onMore={details.show} />
          <CardMeta parts={parts} after={details.toggle} />
        </span>
        <SearchSnippet row={row} ctx={ctx} />
      </div>
      <GridPreview row={row} ctx={ctx} preview={preview} where={details.layer} />
      {details.drawer}
    </div>
  )
}

export function ArtifactCard({
  row,
  ctx,
  preview,
}: {
  row: ArtifactRowData
  ctx: RowContext
  preview?: ReactNode
}) {
  if (preview && ctx.look && row.is_space) return <SpaceCard row={row} ctx={ctx} />
  if (preview && ctx.look) return <CoverCard row={row} ctx={ctx} preview={preview} />
  const { label } = dateText(row.effective_updated_at ?? row.updated_at, undefined, ctx.look)
  const created = dateText(row.effective_created_at ?? row.created_at, undefined, ctx.look).label
  const agent = row.created_by_agent_name
  const flags = seen(ctx, 'marks') ? rowFlags(row, ctx.me, undefined, ctx.unpublished) : []
  const tags = chipGroups(row, ctx).flatMap((group) => group.chips)
  const stateShown = seen(ctx, 'status') && statusMark(row) !== null
  const meta = [
    seen(ctx, 'made_by')
      ? agent
        ? `${agent}, ${agentOwner(row, ctx.me, ctx.look)}`
        : ownerName(row, ctx.me, ctx.look)
      : null,
    seen(ctx, 'access') ? (accessShort(row) ?? (row.app ? null : '—')) : null,
    seen(ctx, 'created') ? `Created ${created.toLowerCase()}` : null,
    seen(ctx, 'opens') && row.opens_total !== null && row.opens_total !== undefined
      ? opensText(row).label
      : null,
    seen(ctx, 'edited') ? label : null,
  ].filter((part): part is string => part !== null)
  return (
    <div className="tw:flex tw:min-w-0 tw:flex-col tw:gap-1">
      {preview && <ClassicGridPreview row={row} ctx={ctx} preview={preview} />}
      <TitleLine
        row={row}
        ctx={ctx}
        lead={ctx.kinds ? <KindMark row={row} size={24} /> : undefined}
        actions={
          <span className="tw:flex tw:items-center">
            <WatchButton row={row} ctx={ctx} />
            <RowMenu row={row} ctx={ctx} />
          </span>
        }
        wrap
        showFlags={false}
      />
      {ctx.look && !row.is_space && <SpacePath row={row} ctx={ctx} />}
      {(seen(ctx, 'summary') ||
        (row.is_space ? spaceFacts(row) : !ctx.look && seen(ctx, 'spaces') && inSpaces(row))) && (
        <SummaryLine
          row={row}
          summary={seen(ctx, 'summary')}
          search={ctx.searchMode === true}
          spaces={!ctx.look && seen(ctx, 'spaces')}
        />
      )}
      {flags.length > 0 && (
        <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">{flags}</span>
      )}
      {ctx.look ? (
        <CardTags row={row} ctx={ctx} limit={3} />
      ) : (
        tags.length > 0 && (
          <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">{tags}</span>
        )
      )}
      {(meta.length > 0 || stateShown) && (
        <span
          className="tw:flex tw:flex-wrap tw:items-center tw:gap-x-1.5 tw:text-xs"
          style={{ color: T.textMuted }}
        >
          {stateShown &&
            (row.app ? (
              <AppStatus row={row} />
            ) : (
              <span className="tw:whitespace-nowrap">
                <ArtifactState row={row} />
              </span>
            ))}
          {meta.map((part, i) => (
            <span key={part + i} className="tw:whitespace-nowrap">
              {i > 0 || stateShown ? `· ${part}` : part}
            </span>
          ))}
        </span>
      )}
    </div>
  )
}

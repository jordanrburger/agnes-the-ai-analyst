import { AppLink } from '../../patterns/AppLink'
import { BrainArtifactMark } from '../artifact-brain/BrainArtifactMark'
import { Badge, Button, Checkbox, Toggle, Tooltip } from '@keboola/design'
import { OverflowMenu, type OverflowMenuItem } from '../../patterns/OverflowMenu'
import { PersonAvatar } from '../../patterns/PersonAvatar'
import {
  Activity,
  Bot,
  Building2,
  Calendar,
  EllipsisIcon,
  Eye,
  Globe,
  Link2,
  Lock,
  ScanSearch,
  Server,
  MessageSquare,
  Shield,
  Users,
  FolderIcon,
} from '@keboola/design/icons'
import {
  Fragment,
  useRef,
  useState,
  type HTMLAttributes,
  type MouseEvent,
  type ReactNode,
} from 'react'
import {
  formatExact,
  formatTimestamp,
  KindTile,
  StatusMark,
  TagChip,
  type Column,
  SpaceFolderCard,
} from '../../patterns'
import { readableName } from '../library/ask'
import { HOSTING_HINTS, HOSTING_LABEL, hostingWord } from '../data-apps-index/state'
import { useLookNext } from '../../patterns/look'
import {
  KIND_HINTS,
  NOT_PUBLISHED,
  SPACE,
  kindOf,
  appStatus,
  hostingOf,
  isUnpublished,
  visibleAsAdmin,
} from './appRows'
import { Snippet } from './Snippet'
import { canPreview, coverImageUrl, isScreenshot } from './ArtifactPreview'
import { T } from './styles'
import type { ArtifactRowData } from './types'
import type { Property } from './Display'
import { artifactCount } from '../artifact-detail/InSpaces'
import { pluralWord, pluralize } from '../../patterns/pluralize'
import { formatNumber } from '../../patterns/numberFormat'

const EXPIRY_WARNING_DAYS = 14
const DAY_MS = 86_400_000
const ICON = 14

export interface RowContext {
  me: string | null
  appOpenHref?: (row: ArtifactRowData) => string | null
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
  viewer?: boolean
  onShare?: (row: ArtifactRowData) => void
  onQuickLook?: (row: ArtifactRowData) => void
  canWebEdit?: (row: ArtifactRowData) => boolean
  onWebEdit?: (row: ArtifactRowData) => void
  onAddToSpace?: (rows: ArtifactRowData[]) => void
  currentSpace?: string
  modifierOpen?: boolean
  look?: boolean
  kinds?: boolean
  unpublished?: ReadonlySet<string>
  searchMode?: boolean
  pageLinks?: boolean
  thumbFor?: (id: string) => string | null
  selectable?: boolean
  appLook?: boolean
  rowMenu?: (row: ArtifactRowData) => ReactNode
  status?: (row: ArtifactRowData) => ReactNode
  quiet?: (row: ArtifactRowData) => boolean
  hosting?: boolean
  /** The date a card's byline shows; `created` while the list is ordered by creation, so the dates read in order. */
  cardDate?: 'edited' | 'created'
}

const PAGE_ID = /^[A-Za-z0-9_-]{1,128}$/

function inAgnesHref(row: ArtifactRowData, ctx: Pick<RowContext, 'appOpenHref'>): string | null {
  return row.app ? (ctx.appOpenHref?.(row) ?? null) : null
}

function opensInNewTab(
  row: ArtifactRowData,
  ctx: Pick<RowContext, 'viewer' | 'pageLinks' | 'appOpenHref'>,
): string | null {
  if (inAgnesHref(row, ctx)) return null
  return ctx.viewer && !row.app ? null : readerUrl(row, ctx.pageLinks)
}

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
  else
    window.location.assign(
      ctx.viewer && !row.app ? ctx.detailsHref(row, 'pd-sheet') : ctx.detailsHref(row),
    )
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

function Hosting({ row }: { row: ArtifactRowData }) {
  if (!row.app) return null
  const word = hostingOf(row.app)
  const Icon = word === 'Linked' ? Link2 : Server
  return (
    <Tooltip tooltip={HOSTING_HINTS[word]} triggerAsChild>
      <span className="artifact-card__hosting" tabIndex={0}>
        <Icon aria-hidden size={13} />
        {hostingWord(word)}
      </span>
    </Tooltip>
  )
}

function serviceAppFlag(row: ArtifactRowData): ReactNode[] {
  const account = row.app?.service_account
  if (!account) return []
  return [
    <Badge key="service" color="teal-inverse">
      {`Service app · Runs as ${account.name ?? 'a service account'}`}
    </Badge>,
  ]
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
  flags.push(...serviceAppFlag(row))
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
  if (row.status !== 'final') return null
  return (
    <>
      <span>Final</span>
      {row.brain_state === 'added' && <BrainArtifactMark domainLabel={row.brain_domain_label} />}
    </>
  )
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
  showKindFlags = false,
  status,
}: {
  row: ArtifactRowData
  ctx: RowContext
  actions?: ReactNode
  lead?: ReactNode
  wrap?: boolean
  showFlags?: boolean
  showKindFlags?: boolean
  status?: ReactNode
}) {
  const flags = showFlags
    ? rowFlags(row, ctx.me, undefined, ctx.unpublished)
    : showKindFlags
      ? serviceAppFlag(row)
      : []
  const opens = opensInNewTab(row, ctx)
  const link = {
    href: opens || (inAgnesHref(row, ctx) ?? ctx.detailsHref(row)),
    external: Boolean(opens),
    onClick: toggleWhileSelecting(row, ctx),
  }
  return (
    <div className={`tw:flex tw:min-w-0 tw:gap-2 ${wrap ? 'tw:items-start' : 'tw:items-center'}`}>
      {lead}
      <AppLink
        {...link}
        data-row-title={row.id}
        data-card-title=""
        className={`${wrap ? 'tw:line-clamp-2' : ctx.look ? 'tw:max-w-full tw:shrink tw:truncate' : 'tw:max-w-full tw:shrink-0 tw:truncate'} tw:relative tw:rounded tw:text-sm tw:font-semibold tw:focus-visible:outline-none tw:focus-visible:ring-2 tw:focus-visible:ring-ring/50`}
        style={{
          textDecoration: 'none',
          ...((row.app && isUnpublished(row.app)) || ctx.quiet?.(row)
            ? { color: T.textSecondary }
            : {}),
        }}
        title={row.title || undefined}
      >
        {row.title || 'Untitled artifact'}
      </AppLink>

      {status && <span className="tw:flex tw:shrink-0 tw:items-center">{status}</span>}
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
      <TitleLine
        row={row}
        ctx={ctx}
        showFlags={seen(ctx, 'marks')}
        showKindFlags
        status={ctx.look && !row.is_space && seen(ctx, 'status') ? statusOf(row, ctx) : undefined}
      />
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
  const agentLine = owner === 'You' ? 'Your agent' : `${owner}’s agent`
  return (
    <div className="tw:flex tw:min-w-0 tw:flex-col">
      <span className="tw:flex tw:min-w-0 tw:items-center tw:gap-1.5 tw:text-sm">
        <Bot aria-hidden size={ICON} style={{ color: T.agentInk, flexShrink: 0 }} />
        <span className="tw:truncate" title={row.created_by_agent_name}>
          {row.created_by_agent_name}
        </span>
      </span>
      <span className="tw:truncate tw:text-xs" title={agentLine} style={{ color: T.textMuted }}>
        {agentLine}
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
  selected: 'People and groups',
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
  if (label === 'selected') return 'Only the people and groups it is shared with can open it.'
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
  if (row.status === 'trashed' || row.app || row.workflow) return null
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

function lookable(row: ArtifactRowData, ctx: RowContext): boolean {
  if (row.app) return ctx.appLook === true
  if (row.workflow) return true
  return !row.is_space && canPreview(row)
}

export function QuickLookButton({ row, ctx }: { row: ArtifactRowData; ctx: RowContext }) {
  if (!ctx.onQuickLook || !lookable(row, ctx)) return null
  const open = ctx.onQuickLook
  return (
    <Tooltip tooltip="Quick look (Space bar)" triggerAsChild>
      <Button
        type="button"
        variant="invisible"
        size="small"
        aria-label={`Quick look at ${row.title || 'Untitled artifact'}`}
        onClick={() => open(row)}
      >
        <ScanSearch aria-hidden size={15} />
      </Button>
    </Tooltip>
  )
}

export function rowMenuItems(row: ArtifactRowData, ctx: RowContext): OverflowMenuItem[] {
  const app = row.app
  const settingsInSheet = !app && ctx.viewer === true
  const canEdit = row.capabilities?.edit === true
  const trashed = row.status === 'trashed'
  const canManage = app ? app.can_edit : canEdit
  const select: OverflowMenuItem[] =
    NO_HOVER && ctx.selectable !== false && ctx.checked.size === 0
      ? [{ label: 'Select', onSelect: () => ctx.onCheck(row, true) }]
      : []
  const open: OverflowMenuItem[] =
    row.url && !trashed
      ? [
          {
            label: app
              ? 'Open app'
              : row.is_space
                ? 'Open space page in new tab'
                : 'Open in new tab',
            href: row.url,
            external: true,
          },
        ]
      : []
  const edit: OverflowMenuItem[] =
    ctx.canWebEdit?.(row) === true
      ? [
          {
            label: 'Edit',
            onSelect: () => ctx.onWebEdit?.(row),
          },
        ]
      : []
  const details: OverflowMenuItem = {
    label: settingsInSheet
      ? canEdit
        ? 'Settings…'
        : 'Details…'
      : canManage
        ? 'Open settings'
        : 'Open details',
    href: settingsInSheet ? ctx.detailsHref(row, 'pd-sheet') : ctx.detailsHref(row),
  }
  const copy: OverflowMenuItem[] =
    (app || row.url) && !trashed
      ? [
          {
            label: 'Copy link',
            onSelect: () => ctx.onCopyLink(app ? { ...row, url: app.url, share_url: null } : row),
          },
        ]
      : []
  const labels: OverflowMenuItem[] =
    !trashed && (!app || row.my_tags != null)
      ? [{ label: 'Edit my labels…', href: ctx.detailsHref(row, app ? 'labels' : 'pd-tags') }]
      : []
  const space: OverflowMenuItem[] =
    !trashed && !app && ctx.onAddToSpace
      ? [{ label: 'Add to space…', onSelect: () => ctx.onAddToSpace?.([row]) }]
      : []
  const share: OverflowMenuItem[] =
    row.capabilities?.share === true && !trashed
      ? [
          (app || ctx.viewer) && ctx.onShare
            ? { label: 'Share…', onSelect: () => ctx.onShare?.(row) }
            : { label: 'Share…', href: ctx.detailsHref(row, 'share') },
        ]
      : []
  const statusItem: OverflowMenuItem[] =
    row.status === 'draft' || row.status === 'final'
      ? [
          {
            label: row.status === 'final' ? 'Reopen as draft' : 'Mark as final',
            onSelect: () => ctx.onSetStatus(row, row.status === 'final' ? 'draft' : 'final'),
            separator: true,
          },
        ]
      : []
  const lifecycle: OverflowMenuItem[] =
    canEdit && !trashed
      ? [
          ...statusItem,
          {
            label: 'Move to trash',
            onSelect: () => ctx.onTrash(row),
            separator: statusItem.length === 0,
          },
        ]
      : []
  const restore: OverflowMenuItem[] =
    canManage && trashed ? [{ label: 'Restore', onSelect: () => ctx.onRestore(row) }] : []
  return [
    ...select,
    ...open,
    ...edit,
    details,
    ...copy,
    ...labels,
    ...space,
    ...share,
    ...lifecycle,
    ...restore,
  ]
}

export function RowMenu({ row, ctx }: { row: ArtifactRowData; ctx: RowContext }) {
  if (ctx.rowMenu) return <>{ctx.rowMenu(row)}</>
  const title = row.title || 'Untitled artifact'
  return (
    <OverflowMenu
      label={`Actions for ${title}`}
      items={rowMenuItems(row, ctx)}
      trigger={
        <Button type="button" variant="invisible" size="small" aria-label={`Actions for ${title}`}>
          <EllipsisIcon aria-hidden size={16} />
        </Button>
      }
    />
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
  const opens = opensInNewTab(row, ctx)
  const href = opens ?? inAgnesHref(row, ctx) ?? (ctx.viewer ? ctx.detailsHref(row) : null)
  if (!href) return <>{preview}</>
  return (
    <AppLink
      href={href}
      external={opens !== null}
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

const LONG_PRESS_MS = 450
const LONG_PRESS_SLOP = 10

type PressProps = Pick<
  HTMLAttributes<HTMLDivElement>,
  | 'onPointerDown'
  | 'onPointerMove'
  | 'onPointerUp'
  | 'onPointerCancel'
  | 'onContextMenu'
  | 'onClickCapture'
  | 'style'
>

function useLongPressSelect(row: ArtifactRowData, ctx: RowContext): PressProps {
  const timer = useRef<number | null>(null)
  const origin = useRef<{ x: number; y: number } | null>(null)
  const fired = useRef(false)
  const cancel = () => {
    if (timer.current !== null) window.clearTimeout(timer.current)
    timer.current = null
  }
  const select = () => {
    cancel()
    fired.current = true
    ctx.onCheck(row, true)
    navigator.vibrate?.(10)
  }
  return {
    style: { WebkitTouchCallout: 'none' },
    onPointerDown: (event) => {
      fired.current = false
      if (event.pointerType !== 'touch' || ctx.checked.size > 0 || ctx.selectable === false) return
      origin.current = { x: event.clientX, y: event.clientY }
      cancel()
      timer.current = window.setTimeout(select, LONG_PRESS_MS)
    },
    onPointerMove: (event) => {
      const start = origin.current
      if (!start || timer.current === null) return
      if (Math.hypot(event.clientX - start.x, event.clientY - start.y) > LONG_PRESS_SLOP) cancel()
    },
    onPointerUp: cancel,
    onPointerCancel: cancel,
    onContextMenu: (event) => {
      if (timer.current !== null) select()
      if (fired.current) event.preventDefault()
    },
    onClickCapture: (event) => {
      if (!fired.current) return
      fired.current = false
      event.preventDefault()
      event.stopPropagation()
    },
  }
}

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
  const shown = near || ctx.checked.size > 0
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
      id: 'hosting',
      header: HOSTING_LABEL,
      cell: (row) => (
        <span className="tw:text-sm tw:text-muted-foreground">
          <Hosting row={row} />
        </span>
      ),
      col: { width: '112px' },
    },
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
        <span className="row-actions">
          {ctx.onQuickLook &&
            (lookable(row, ctx) ? (
              <QuickLookButton row={row} ctx={ctx} />
            ) : (
              <span aria-hidden className="row-actions__slot" />
            ))}
          <WatchButton row={row} ctx={ctx} />
          <RowMenu row={row} ctx={ctx} />
        </span>
      ),
      col: { width: ctx.onQuickLook ? '128px' : '96px' },
    },
  ]
  const optional = new Set<string>(['status', 'made_by', 'access', 'created', 'opens', 'edited'])
  const wanted = all.filter(
    (c) =>
      !(ctx.look && c.id === 'status') &&
      !(ctx.selectable === false && c.id === 'select') &&
      !(!ctx.hosting && c.id === 'hosting') &&
      (!optional.has(c.id) || seen(ctx, c.id as Property)),
  )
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
  if (row.status === 'final')
    return (
      <>
        <StatusMark tone="ready" label="Final" />
        {row.brain_state === 'added' && <BrainArtifactMark domainLabel={row.brain_domain_label} />}
      </>
    )
  return null
}

function statusOf(row: ArtifactRowData, ctx: RowContext): ReactNode {
  return ctx.status ? ctx.status(row) : cardStatus(row)
}

function createdPhrase(label: string): string {
  if (/^[A-Z][a-z]{2} \d/.test(label)) return `Created ${label}`
  const lower = label.toLowerCase()
  return `Created ${lower === 'now' ? 'just now' : lower}`
}

function cardParts(row: ArtifactRowData, ctx: RowContext): { key: string; node: ReactNode }[] {
  const byCreated = ctx.cardDate === 'created'
  const edited = byCreated
    ? dateText(row.effective_created_at ?? row.created_at, undefined, true)
    : dateText(row.effective_updated_at ?? row.updated_at, undefined, true)
  const owner = ownerName(row, ctx.me, true)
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
            node: (
              <span title={`${byCreated ? 'Created' : 'Edited'} ${edited.title ?? edited.label}`}>
                {byCreated ? createdPhrase(edited.label) : edited.label}
              </span>
            ),
          },
        ]
      : []),
    ...(ctx.hosting && row.app ? [{ key: 'hosting', node: <Hosting row={row} /> }] : []),
    ...(row.is_space && seen(ctx, 'spaces')
      ? [
          {
            key: 'count',
            node: (
              <span>
                {(row.space_member_count ?? 0) === 0
                  ? 'No artifacts yet'
                  : artifactCount(row.space_member_count ?? 0, row.space_locked_count ?? 0)}
              </span>
            ),
          },
        ]
      : []),
  ]
}

const ACCESS_ICONS = {
  only_owner: Lock,
  selected: Users,
  everyone: Building2,
  public: Globe,
} as const

function cardFacts(
  row: ArtifactRowData,
  ctx: RowContext,
): { key: string; name: string; icon: ReactNode; text: string; title: string }[] {
  const createdAt = row.effective_created_at ?? row.created_at
  const access = accessShort(row)
  const AccessIcon = row.access_label ? ACCESS_ICONS[row.access_label] : null
  const hidden = row.opens_total === null || row.opens_total === undefined
  return [
    ...(seen(ctx, 'created') && !(ctx.cardDate === 'created' && seen(ctx, 'edited'))
      ? [
          {
            key: 'created',
            name: 'Created',
            icon: <Calendar aria-hidden size={13} />,
            text: formatTimestamp(createdAt, { mode: 'absolute', dateOnly: true }),
            title: `Created ${formatExact(createdAt) || ''}`.trim(),
          },
        ]
      : []),
    ...(seen(ctx, 'opens') && !row.is_space && !hidden
      ? [
          {
            key: 'opens',
            name: 'Opens',
            icon: <Eye aria-hidden size={13} />,
            text: opensText(row).label,
            title: opensText(row).title,
          },
        ]
      : []),
    ...(seen(ctx, 'access') && access && AccessIcon
      ? [
          {
            key: 'access',
            name: 'Access',
            icon: <AccessIcon aria-hidden size={13} />,
            text: access,
            title: `Access: ${access}`,
          },
        ]
      : []),
  ]
}

function CardFacts({ row, ctx }: { row: ArtifactRowData; ctx: RowContext }) {
  const facts = cardFacts(row, ctx)
  if (facts.length === 0) return null
  return (
    <span className="artifact-card__facts">
      {facts.map((fact) => (
        <span key={fact.key} className="artifact-card__fact" title={fact.title}>
          {fact.icon}
          {fact.key === 'opens' ? null : <span className="tw:sr-only">{`${fact.name} `}</span>}
          <span>{fact.text}</span>
        </span>
      ))}
    </span>
  )
}

function CardMeta({ parts }: { parts: { key: string; node: ReactNode }[] }) {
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
    </span>
  )
}

function SearchSnippet({ row }: { row: ArtifactRowData }) {
  if (!row.search_snippet) return null
  return <SummaryLine row={row} summary search compact withFacts={false} />
}

function WhereLine({ row, ctx }: { row: ArtifactRowData; ctx: RowContext }) {
  if (!seen(ctx, 'spaces')) return null
  const spaces = (row.spaces ?? []).filter((space) => space.id !== ctx.currentSpace)
  if (spaces.length === 0) return null
  return (
    <span className="artifact-card__where">
      <FolderIcon aria-hidden size={13} className="artifact-card__where-icon" />
      <span
        className="artifact-card__where-text"
        title={spaces.map((space) => space.title).join(', ')}
      >
        {ctx.currentSpace && 'Also in '}
        {spaces.map((space, index) => (
          <Fragment key={space.id}>
            {index > 0 && ', '}
            <AppLink
              href={ctx.detailsHref({ ...row, id: space.id, app: undefined, is_space: true })}
              className="artifact-card__where-link"
              data-row-activate-ignore
              onClick={(event) => event.stopPropagation()}
            >
              {space.title}
            </AppLink>
          </Fragment>
        ))}
      </span>
    </span>
  )
}

function CardBadges({ row, ctx }: { row: ArtifactRowData; ctx: RowContext }) {
  const status = seen(ctx, 'status') && !row.is_space ? statusOf(row, ctx) : null
  const flags = seen(ctx, 'marks')
    ? rowFlags(row, ctx.me, undefined, ctx.unpublished)
    : serviceAppFlag(row)
  if (!status && flags.length === 0) return null
  return (
    <span className="card-badges">
      {status}
      {flags}
    </span>
  )
}

function CardTile({
  row,
  ctx,
  preview,
}: {
  row: ArtifactRowData
  ctx: RowContext
  preview: ReactNode
}) {
  return (
    <div className="artifact-card__tile">
      <PreviewLink row={row} ctx={ctx} preview={preview} />
      <CardBadges row={row} ctx={ctx} />
      {ctx.selectable !== false && (
        <span className="artifact-card__select card-control card-control--select">
          <SelectCell row={row} ctx={ctx} />
        </span>
      )}
      <span className="artifact-card__actions card-control" data-row-actions>
        <QuickLookButton row={row} ctx={ctx} />
        <WatchButton row={row} ctx={ctx} />
      </span>
    </div>
  )
}

function CardCaption({ row, ctx }: { row: ArtifactRowData; ctx: RowContext }) {
  const parts = cardParts(row, ctx)
  const tagged =
    (seen(ctx, 'topics') && (row.all_topics ?? []).length > 0) ||
    (seen(ctx, 'tags') && (row.my_tags ?? []).length > 0)
  const where = !row.is_space && seen(ctx, 'spaces') && (row.spaces ?? []).length > 0
  return (
    <div className="artifact-card__caption">
      <div className="artifact-card__name">
        <TitleLine
          row={row}
          ctx={ctx}
          lead={ctx.kinds === false ? undefined : <KindMark row={row} size={18} />}
          showFlags={false}
        />
        <span className="artifact-card__more" data-row-actions>
          <RowMenu row={row} ctx={ctx} />
        </span>
      </div>
      {parts.length > 0 && <CardMeta parts={parts} />}
      {(where || tagged) && (
        <div className="artifact-card__context">
          {where && <WhereLine row={row} ctx={ctx} />}
          {tagged && <CardTags row={row} ctx={ctx} limit={1} />}
        </div>
      )}
      <CardFacts row={row} ctx={ctx} />
      <SearchSnippet row={row} />
    </div>
  )
}

function CoverCard({
  row,
  ctx,
  preview,
  press,
}: {
  row: ArtifactRowData
  ctx: RowContext
  preview: ReactNode
  press: PressProps
}) {
  return (
    <div
      {...press}
      data-card-id={row.id}
      className="artifact-card"
      data-selecting={ctx.checked.size > 0 ? '' : undefined}
      data-checked={ctx.checked.has(row.id) ? '' : undefined}
    >
      <CardTile row={row} ctx={ctx} preview={preview} />
      <CardCaption row={row} ctx={ctx} />
    </div>
  )
}

function SpaceCard({
  row,
  ctx,
  press,
}: {
  row: ArtifactRowData
  ctx: RowContext
  press: PressProps
}) {
  const items = row.space_preview_items
  const titles = items ? items.map((item) => item.title) : (row.space_preview ?? [])
  return (
    <div
      {...press}
      data-card-id={row.id}
      className="artifact-card"
      data-selecting={ctx.checked.size > 0 ? '' : undefined}
      data-checked={ctx.checked.has(row.id) ? '' : undefined}
    >
      <SpaceFolderCard
        seed={row.id}
        titles={titles}
        cover={isScreenshot(row) ? null : (ctx.thumbFor?.(row.id) ?? coverImageUrl(row))}
        badges={seen(ctx, 'marks') ? <CardBadges row={row} ctx={ctx} /> : null}
        select={<SelectCell row={row} ctx={ctx} />}
        actions={<WatchButton row={row} ctx={ctx} />}
        pocket={(sheets) => <PreviewLink row={row} ctx={ctx} preview={sheets} />}
      />
      {titles.length > 0 && <span className="tw:sr-only">{`Contains ${titles.join(', ')}`}</span>}
      <CardCaption row={row} ctx={ctx} />
    </div>
  )
}

function CardTags({
  row,
  ctx,
  limit = 2,
}: {
  row: ArtifactRowData
  ctx: RowContext
  limit?: number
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
  const items = all
  if (items.length === 0) return null
  const shown = items.slice(0, limit)
  const rest = items.slice(limit)
  return (
    <span className="card-tags">
      <span className="card-tags__list">
        {shown.map((item) =>
          item.mine ? (
            <TagChip
              key={`mine:${item.tag}`}
              active={item.active}
              icon={<Lock aria-hidden />}
              title={`${item.tag}: my label, only you see it`}
              pill
            >
              {item.tag}
            </TagChip>
          ) : (
            <TagChip
              key={`public:${item.tag}`}
              pill
              active={item.active}
              onSelect={ctx.onTopic ? () => ctx.onTopic?.(item.tag) : undefined}
              selectLabel={
                item.active ? `Remove tag filter ${item.tag}` : `Filter by tag ${item.tag}`
              }
            >
              {item.tag}
            </TagChip>
          ),
        )}
      </span>
      {rest.length > 0 && (
        <span className="card-more" title={rest.map((item) => item.tag).join(', ')}>
          {`+${formatNumber(rest.length)}`}
        </span>
      )}
    </span>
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
  const press = useLongPressSelect(row, ctx)
  if (preview && ctx.look && row.is_space) return <SpaceCard row={row} ctx={ctx} press={press} />
  if (preview && ctx.look) return <CoverCard row={row} ctx={ctx} preview={preview} press={press} />
  const { label } = dateText(row.effective_updated_at ?? row.updated_at, undefined, ctx.look)
  const created = dateText(row.effective_created_at ?? row.created_at, undefined, ctx.look).label
  const agent = row.created_by_agent_name
  const flags = seen(ctx, 'marks')
    ? rowFlags(row, ctx.me, undefined, ctx.unpublished)
    : serviceAppFlag(row)
  const tags = chipGroups(row, ctx).flatMap((group) => group.chips)
  const ownStatus = ctx.status?.(row) ?? null
  const stateShown = seen(ctx, 'status') && (ownStatus !== null || statusMark(row) !== null)
  const meta = [
    seen(ctx, 'made_by')
      ? agent
        ? `${agent}, ${agentOwner(row, ctx.me, ctx.look)}`
        : ownerName(row, ctx.me, ctx.look)
      : null,
    seen(ctx, 'access') ? (accessShort(row) ?? (row.app ? null : '—')) : null,
    seen(ctx, 'created') && !(ctx.cardDate === 'created' && seen(ctx, 'edited'))
      ? createdPhrase(created)
      : null,
    seen(ctx, 'opens') && row.opens_total !== null && row.opens_total !== undefined
      ? opensText(row).label
      : null,
    seen(ctx, 'edited') ? (ctx.cardDate === 'created' ? createdPhrase(created) : label) : null,
  ].filter((part): part is string => part !== null)
  const selecting = ctx.checked.size > 0 && !preview
  return (
    <div {...press} data-card-id={row.id} className="tw:flex tw:min-w-0 tw:flex-col tw:gap-1">
      {preview && <ClassicGridPreview row={row} ctx={ctx} preview={preview} />}
      <TitleLine
        row={row}
        ctx={ctx}
        lead={
          selecting ? (
            <SelectCell row={row} ctx={ctx} />
          ) : ctx.kinds ? (
            <KindMark row={row} size={24} />
          ) : undefined
        }
        actions={
          <span className="tw:flex tw:items-center">
            <QuickLookButton row={row} ctx={ctx} />
            <WatchButton row={row} ctx={ctx} />
            <RowMenu row={row} ctx={ctx} />
          </span>
        }
        wrap
        showFlags={false}
      />
      {ctx.look && !row.is_space && (row.spaces?.length ?? 0) > 0 && (
        <WhereLine row={row} ctx={ctx} />
      )}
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
            (ownStatus !== null ? (
              ownStatus
            ) : row.app ? (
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

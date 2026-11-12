import { Tooltip } from '@keboola/design'
import { Lock } from '@keboola/design/icons'
import {
  displayName,
  isOrganizationOwner,
  ORGANIZATION_OWNER,
  publishedByOrganization,
} from './display'
import { Fragment, type MouseEvent, type ReactNode } from 'react'
import {
  AccessCell,
  AppLink,
  AuthorTrust,
  KindTile,
  TagChip,
  ResourceName,
  SHARING_PENDING,
  SIGN_IN_WORDS,
  SignInStatus,
  STATUS_WORDS,
  StatusMark,
  type CardContext,
  type Column,
  type DisplayField,
  type KindGlyphProps,
  type OverflowMenuItem,
  type TrustLevel,
  shortDate,
  toDate,
} from '../../patterns'
import { AgentsUseIt, isAddedByAdmin, showsAgentsColumn } from './AgentsUseIt'
import { McpIcon, mcpLogoSrc } from '../mcp-sources/McpIcon'
import { accessLabel, accessProps, canMakePrivate, inReview, ownerLine } from './sharing'
import { isChild, isFolder, isMovable, signInState, type Entry, type ViewId } from './types'
import { formatAbsolute } from '../../patterns/timeFormat'
import { pluralize } from '../../patterns/pluralize'

type FieldId =
  | 'kind'
  | 'format'
  | 'items'
  | 'trust'
  | 'marketplace'
  | 'status'
  | 'owner'
  | 'sharing'
  | 'access'
  | 'added'
  | 'usage'
  | 'tags'

const FIELD_ORDER: readonly FieldId[] = [
  'kind',
  'format',
  'items',
  'marketplace',
  'status',
  'trust',
  'usage',
  'owner',
  'sharing',
  'access',
  'tags',
  'added',
]

const FIELD_LABELS: Record<FieldId, { label: string; hint?: string }> = {
  kind: { label: 'Kind' },
  format: { label: 'Format' },
  items: { label: 'Items' },
  trust: { label: 'Trust' },
  marketplace: { label: 'Marketplace' },
  status: { label: 'Status' },
  owner: { label: 'Owner' },
  sharing: { label: 'Sharing' },
  access: { label: 'Access' },
  added: { label: 'Added' },
  usage: { label: 'Usage', hint: 'Last 30 days' },
  tags: { label: 'Tags' },
}

export type FieldScope = ViewId | 'all'

const VIEW_FIELDS: Record<FieldScope, { defaults: FieldId[]; extra: FieldId[] }> = {
  all: {
    defaults: ['kind'],
    extra: ['format', 'items', 'owner', 'sharing', 'access', 'tags', 'added'],
  },
  data: { defaults: ['kind'], extra: ['owner', 'sharing', 'access', 'tags', 'added'] },
  files: { defaults: ['format', 'owner', 'sharing'], extra: ['tags', 'added'] },
  memory: { defaults: ['items'], extra: ['access', 'tags', 'added'] },
  skills: {
    defaults: ['owner', 'sharing'],
    extra: ['trust', 'usage', 'marketplace', 'tags', 'added'],
  },
  plugins: {
    defaults: ['owner', 'sharing'],
    extra: ['trust', 'usage', 'marketplace', 'tags', 'added'],
  },
  connections: { defaults: ['status'], extra: ['owner', 'access', 'tags', 'added'] },
}

export function fieldDefs(view: FieldScope, byKind: boolean): DisplayField[] {
  const { defaults, extra } = VIEW_FIELDS[view]
  const offered = new Set<FieldId>([...defaults, ...extra])
  if (byKind) offered.delete('kind')
  return FIELD_ORDER.filter((key) => offered.has(key)).map((key) => ({
    key,
    ...FIELD_LABELS[key],
  }))
}

export function fieldsShown(
  view: FieldScope,
  byKind: boolean,
  chosen: readonly string[] | null,
): string[] {
  const offered = new Set(fieldDefs(view, byKind).map((f) => f.key))
  const wanted = chosen ?? VIEW_FIELDS[view].defaults
  return wanted.filter((key) => offered.has(key))
}

type Glyph = KindGlyphProps['kind']
const GLYPH_ALIASES: Record<string, Glyph> = {
  recipes: 'recipe',
  plugin: 'plugins',
  files: 'library',
}
const GLYPHS = new Set<string>([
  'group',
  'doc',
  'plugins',
  'memory',
  'agent',
  'data',
  'library',
  'recipe',
  'skill',
  'table',
  'flag',
  'bulb',
  'folder',
  'connection',
  'app',
  'definitions',
])

export function glyphOf(entry: Entry): Glyph {
  const name = entry.page.glyph || entry.section.glyph
  const alias = GLYPH_ALIASES[name]
  if (alias) return alias
  return GLYPHS.has(name) ? (name as Glyph) : 'fallback'
}

export interface ColumnContext {
  instanceName: string
  view: FieldScope
  fields: readonly string[]
  rows: readonly Entry[]
  byKind: boolean
  alignExpand: boolean
  expanded: ReadonlySet<string>
  showUnverifiedTrust: boolean
  onToggleFolder: (entry: Entry) => void
  onToggleAgents: (entry: Entry, next: boolean) => void
  onShare: (entry: Entry) => void
  onMakePrivate: (entry: Entry) => void
  onMove: (entry: Entry) => void
  onCopyLink: (entry: Entry) => void
  onDetails: (entry: Entry) => void
  detailsHref: (entry: Entry) => string
}

export const toneOf = (entry: Entry) =>
  entry.section.key === 'files' ? undefined : entry.section.kind

export function connectionMark(entry: Entry, size: number): ReactNode {
  if (entry.section.key !== 'mcp_source') return undefined
  return (
    <McpIcon
      slug={entry.connection?.catalog_slug}
      name={entry.connection?.catalog_name || displayName(entry)}
      size={size}
    />
  )
}

export function connectionLogo(entry: Entry) {
  if (entry.section.key !== 'mcp_source') return undefined
  const slug = entry.connection?.catalog_slug
  return {
    src: mcpLogoSrc(slug),
    seed: slug || entry.name,
  }
}

export function EntryMark({ entry, size }: { entry: Entry; size: 32 | 40 }) {
  return (
    connectionMark(entry, size) ?? (
      <KindTile kind={glyphOf(entry)} tone={toneOf(entry)} size={size} />
    )
  )
}

const FACT_SECTIONS = new Set(['memory_domain', 'mcp_source', 'data_package'])

const kindText = (entry: Entry) => (isFolder(entry) ? 'Folder' : entry.page.type_label)
const isOrganization = (entry: Entry) => isOrganizationOwner(entry.page.owner_label)
const personOwner = (entry: Entry) =>
  isOrganization(entry) || entry.page.owner_label === 'You' ? '' : entry.page.owner_label
const setBySelf = (entry: Entry) =>
  entry.page.ownership === 'mine' ||
  entry.page.ownership === 'shared_by_me' ||
  entry.page.visibility === 'private'
function trustText(entry: Entry, showUnverified: boolean): string {
  const { page } = entry
  if (publishedByOrganization(entry)) return 'Organization'
  if (page.verified) return 'Verified'
  if (showUnverified && page.trust_level === 'unverified') return 'Community'
  return ''
}

const isConnected = (entry: Entry) => entry.connection?.state === 'connected'

const statusText = (entry: Entry) =>
  entry.page.status_label ||
  (isConnected(entry)
    ? signInState(entry) === 'connected'
      ? SIGN_IN_WORDS.connected
      : STATUS_WORDS.ready
    : '')

function facts(
  entry: Entry,
  {
    kind,
    covered,
    instanceName,
  }: { kind: boolean; covered: ReadonlySet<string>; instanceName: string },
): ReactNode[] {
  const { page } = entry
  const lead = isFolder(entry)
    ? page.meta_text
    : page.file_format
      ? covered.has('format')
        ? ''
        : page.file_format
      : FACT_SECTIONS.has(entry.section.key) && !covered.has('items')
        ? page.meta_text
        : ''
  return [
    kind && !covered.has('kind') ? kindText(entry) : '',
    lead,
    entry.section.key === 'plugin' && !covered.has('marketplace') ? page.marketplace_label : '',
    page.ingest_label,
    page.status_label && !covered.has('status') ? page.status_label : '',
    covered.has('owner') ? '' : ownerLine(entry, personOwner(entry)),
    covered.has('sharing') || !setBySelf(entry) || !accessLabel(entry) ? (
      ''
    ) : (
      <span data-share-info>
        <AccessCell
          {...accessProps(entry, { instanceName, onShare: noop, onMakePrivate: noop })}
          size="inline"
        />
      </span>
    ),
  ].filter((fact, i, all) => fact && all.indexOf(fact) === i)
}

const noop = () => undefined

function joinFacts(parts: readonly ReactNode[]): ReactNode {
  if (parts.length === 0) return ''
  return (
    <span>
      {parts.map((part, i) => (
        <Fragment key={i}>
          {i > 0 && ' · '}
          {part}
        </Fragment>
      ))}
    </span>
  )
}

function TrustBadge({ entry, showUnverified }: { entry: Entry; showUnverified: boolean }) {
  const level = trustLevel(entry, showUnverified)
  return level ? <AuthorTrust level={level} /> : null
}

function withReview(entry: Entry, text: ReactNode): ReactNode {
  if (!inReview(entry)) return text
  return (
    <>
      <span className="tw:inline-flex tw:items-center tw:whitespace-nowrap">
        <StatusMark tone="draft" label={SHARING_PENDING} />
      </span>
      {text && <> · {text}</>}
    </>
  )
}

function NameCell({
  entry,
  ctx,
  covered,
}: {
  entry: Entry
  ctx: ColumnContext
  covered: ReadonlySet<string>
}) {
  const fileLike = entry.section.key === 'files'
  const factLine = joinFacts(facts(entry, { kind: false, covered, instanceName: ctx.instanceName }))
  const base = fileLike
    ? factLine || entry.description
    : entry.description || entry.page.own_description || factLine
  const second = withReview(entry, base)
  return (
    <ResourceName
      kind={glyphOf(entry)}
      tone={toneOf(entry)}
      mark={connectionMark(entry, 32)}
      title={displayName(entry)}
      href={ctx.detailsHref(entry)}
      linkProps={detailsLink(entry, ctx)}
      meta={second || undefined}
      badge={
        covered.has('trust') || covered.has('owner') ? undefined : (
          <TrustBadge entry={entry} showUnverified={ctx.showUnverifiedTrust} />
        )
      }
      expand={
        isFolder(entry)
          ? {
              open: ctx.expanded.has(entry.key),
              onToggle: () => ctx.onToggleFolder(entry),
              label: `Show files in ${entry.name}`,
            }
          : undefined
      }
      alignWithExpand={ctx.byKind ? entry.section.key === 'files' : ctx.alignExpand}
      nested={isChild(entry)}
    />
  )
}

const addedText = (iso: string | null | undefined) =>
  iso ? formatAbsolute(iso, { dateOnly: true }) : ''

const muted = (text: string) => <span className="index-cell-muted">{text}</span>

interface FieldColumn {
  width: string
  text: (entry: Entry, ctx: ColumnContext) => string
  cell?: (entry: Entry, ctx: ColumnContext) => ReactNode
}

const FIELD_COLUMNS: Record<FieldId, FieldColumn> = {
  kind: { width: '140px', text: kindText },
  format: {
    width: '110px',
    text: (entry) => (isFolder(entry) ? 'Folder' : entry.page.file_format),
  },
  items: { width: '120px', text: (entry) => entry.page.meta_text },
  trust: {
    width: '130px',
    text: (entry, ctx) => trustText(entry, ctx.showUnverifiedTrust),
    cell: (entry, ctx) =>
      trustText(entry, ctx.showUnverifiedTrust) ? (
        <TrustBadge entry={entry} showUnverified={ctx.showUnverifiedTrust} />
      ) : (
        muted('—')
      ),
  },
  marketplace: { width: '170px', text: (entry) => entry.page.marketplace_label },
  status: {
    width: '180px',
    text: statusText,
    cell: (entry) => {
      const signIn = signInState(entry)
      if (signIn) return <SignInStatus state={signIn} quiet />
      const text = statusText(entry)
      return text ? (
        <StatusMark
          tone={entry.page.status_label ? 'needs-you' : isConnected(entry) ? 'ready' : 'draft'}
          label={text}
        />
      ) : null
    },
  },
  owner: {
    width: '230px',
    text: (entry) => entry.page.owner_label,
    cell: (entry, ctx) => {
      const person = isOrganization(entry) ? null : entry.page.owner_label
      const trust = <TrustBadge entry={entry} showUnverified={ctx.showUnverifiedTrust} />
      return (
        <span className="tw:flex tw:min-w-0 tw:items-center tw:gap-1.5 tw:whitespace-nowrap">
          {person && (
            <span className="tw:min-w-0 tw:truncate" title={person}>
              {person}
            </span>
          )}
          {trust}
        </span>
      )
    },
  },
  sharing: {
    width: '190px',
    text: (entry) => accessLabel(entry),
    cell: (entry, ctx) => <SharingBadge entry={entry} ctx={ctx} anchor="data-share" />,
  },
  access: { width: '130px', text: (entry) => entry.page.requirement_label },
  added: { width: '130px', text: (entry) => addedText(entry.page.added_iso) },
  tags: { width: '200px', text: (entry) => cardTopics(entry).join(', ') },
  usage: {
    width: '250px',
    text: (entry) => entry.page.usage_text,
    cell: (entry) =>
      !entry.page.usage_text || entry.page.usage_text === 'No usage yet'
        ? muted(entry.page.usage_text || '—')
        : entry.page.usage_text,
  },
}

const AGENTS_COLUMN_WIDTH = '160px'

const shownOnly = (covered: ReadonlySet<string>, shown: ReadonlySet<string>) =>
  new Set([...covered].filter((key) => shown.has(key)))

export function makeColumns(ctx: ColumnContext): Column<Entry>[] {
  const present = ctx.fields.filter((key): key is FieldId => {
    const field = FIELD_COLUMNS[key as FieldId]
    return field !== undefined && ctx.rows.some((entry) => field.text(entry, ctx) !== '')
  })
  const covered = new Set<string>(present)
  const columns: Column<Entry>[] = [
    {
      id: 'name',
      header: 'Name',
      className: 'tw:w-full',
      cell: (entry, shown) => (
        <NameCell entry={entry} ctx={ctx} covered={shownOnly(covered, shown)} />
      ),
    },
  ]
  for (const key of FIELD_ORDER) {
    if (!covered.has(key)) continue
    const field = FIELD_COLUMNS[key]
    columns.push({
      id: key,
      col: { width: field.width },
      header: FIELD_LABELS[key].label,
      headTitle: FIELD_LABELS[key].hint,
      className: 'tw:whitespace-nowrap',
      cell: (entry) => (
        <span className="tw:block tw:truncate" title={field.text(entry, ctx) || undefined}>
          {(field.cell ?? field.text)(entry, ctx)}
        </span>
      ),
      compact: 'hide',
    })
  }
  if (showsAgentsColumn(ctx.rows))
    columns.push({
      id: 'agents',
      col: { width: AGENTS_COLUMN_WIDTH },
      header: 'Agents use it',
      className: 'tw:whitespace-nowrap',
      cell: (entry) => <AgentsUseIt entry={entry} onToggle={ctx.onToggleAgents} />,
    })
  return columns
}

export function overflowItems(entry: Entry, ctx: ColumnContext): OverflowMenuItem[] {
  const items: OverflowMenuItem[] = [
    { label: 'Details', onSelect: () => ctx.onDetails(entry) },
    { label: 'Open', href: entry.detailPath },
  ]
  if (entry.page.shareable && entry.page.share_type && entry.page.ownership !== 'shared_with_me')
    items.push({ label: 'Share…', onSelect: () => ctx.onShare(entry) })
  if (isMovable(entry) && entry.page.ownership !== 'shared_with_me')
    items.push({ label: 'Move to folder…', onSelect: () => ctx.onMove(entry) })
  if (canMakePrivate(entry))
    items.push({ label: 'Make private', onSelect: () => ctx.onMakePrivate(entry) })
  items.push({ label: 'Copy link', onSelect: () => ctx.onCopyLink(entry) })
  return items
}

export const TABLE_CLASS = 'tw:table-fixed library-table'
export const ACTIONS_COLUMN = { col: { width: '56px' } }

const MAX_CARD_TAGS = 2

export function cardKind(entry: Entry): string {
  const { page } = entry
  if (isFolder(entry)) return 'Folder'
  if (entry.section.key === 'files' && page.file_format) return `File · ${page.file_format}`
  if (entry.section.key === 'mcp_source') {
    const tools = page.meta_text.split(' · ')[0]
    return tools ? `Connection · ${tools}` : 'Connection'
  }
  if (entry.section.key === 'plugin') {
    const n = entry.page.skill_count
    return n ? `Bundle of ${pluralize(n, 'skill')}` : 'Bundle of skills'
  }
  return kindText(entry)
}

export function cardWho(entry: Entry): string {
  if (entry.page.owner_label === 'You') return 'You'
  if (isOrganization(entry)) return ORGANIZATION_OWNER
  return personOwner(entry)
}

function SharingBadge({
  entry,
  ctx,
  anchor,
}: {
  entry: Entry
  ctx: ColumnContext
  anchor: 'data-share' | 'data-card-share'
}) {
  if (!ownsIt(entry) || !accessLabel(entry)) return null
  return (
    <span {...{ [anchor]: '' }}>
      <AccessCell {...accessProps(entry, ctx)} />
    </span>
  )
}

const ownsIt = (entry: Entry) =>
  entry.page.ownership === 'mine' || entry.page.ownership === 'shared_by_me'

export function cardWhen(entry: Entry, now: Date = new Date()): string {
  const at = toDate(entry.page.added_iso)
  return at ? shortDate(at, now) : ''
}

export function cardAttention(entry: Entry): string {
  if (inReview(entry)) return SHARING_PENDING
  const signIn = signInState(entry)
  return signIn && signIn !== 'connected' ? SIGN_IN_WORDS[signIn] : ''
}

function trustLevel(entry: Entry, showUnverified: boolean): TrustLevel | null {
  if (publishedByOrganization(entry)) return 'org'
  if (entry.page.verified) return 'verified'
  if (entry.page.owner_label === 'You' || ownsIt(entry)) return null
  if (showUnverified && entry.page.trust_level === 'unverified') return 'community'
  return null
}

function CardState({ entry }: { entry: Entry }) {
  const attention = cardAttention(entry)
  const signIn = signInState(entry)
  if (attention)
    return signIn ? <SignInStatus state={signIn} /> : <StatusMark tone="draft" label={attention} />
  if (!isAddedByAdmin(entry)) return null
  return (
    <Tooltip tooltip="Your admin added this for you. Your agents always use it." triggerAsChild>
      <span className="library-card__state">
        <Lock aria-hidden size={14} />
        Always on
      </span>
    </Tooltip>
  )
}

export function cardDescription(entry: Entry): string {
  if (entry.section.key === 'mcp_source') {
    const own = entry.description
      .replace(/^\d+ tools? · /, '')
      .replace(/^(You sign in yourself|Shared connection)$/, '')
    if (entry.page.own_description || own) return entry.page.own_description || own
    return entry.connection?.scope === 'per_user'
      ? `Your agents act as you in ${displayName(entry)}.`
      : `Your agents use ${displayName(entry)} through one shared account.`
  }
  return entry.description || entry.page.own_description || ''
}

export function cardTopics(entry: Entry): string[] {
  if (isChild(entry)) return []
  const category =
    entry.section.key === 'data_package' && entry.page.meta_text ? [entry.page.meta_text] : []
  return [...category, ...entry.page.tags].filter(
    (tag, i, list) => list.findIndex((t) => t.toLowerCase() === tag.toLowerCase()) === i,
  )
}

function CardTopics({ entry }: { entry: Entry }) {
  const all = cardTopics(entry)
  if (all.length === 0) return null
  const shown = all.slice(0, MAX_CARD_TAGS)
  const more = all.slice(MAX_CARD_TAGS)
  return (
    <span className="library-card__tags">
      {shown.map((tag) => (
        <TagChip key={tag}>{tag}</TagChip>
      ))}
      {more.length > 0 && <span title={more.join(', ')}>+{more.length}</span>}
    </span>
  )
}

export function detailsLink(entry: Entry, ctx: ColumnContext) {
  return {
    onClick: (event: MouseEvent<HTMLAnchorElement>) => {
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.button !== 0) return
      event.preventDefault()
      ctx.onDetails(entry)
    },
  }
}

export function cardLine(entry: Entry): string {
  return cardDescription(entry) || cardKind(entry)
}

export function cardMeta(entry: Entry, now: Date = new Date()): string {
  const who = cardWho(entry)
  return [who === ORGANIZATION_OWNER ? '' : who, cardWhen(entry, now)].filter(Boolean).join(' · ')
}

export function card(ctx: ColumnContext) {
  return (entry: Entry, { actions }: CardContext) => {
    const trust = trustLevel(entry, false)
    return (
      <div className="library-card">
        <div className="library-card__head">
          <EntryMark entry={entry} size={40} />
          <span className="library-card__text">
            <span className="library-card__name">
              <AppLink href={ctx.detailsHref(entry)} data-card-title {...detailsLink(entry, ctx)}>
                {displayName(entry)}
              </AppLink>
              {trust && trust !== 'community' && <AuthorTrust level={trust} iconOnly />}
            </span>
            <span className="library-card__line" title={cardLine(entry)}>
              {cardLine(entry)}
            </span>
          </span>
        </div>
        {ctx.fields.includes('tags') && <CardTopics entry={entry} />}
        <div className="library-card__meta">
          <span
            className="library-card__facts"
            title={entry.page.added_iso ? `Added ${addedText(entry.page.added_iso)}` : undefined}
          >
            {cardMeta(entry)}
          </span>
          <span className="library-card__end">
            <SharingBadge entry={entry} ctx={ctx} anchor="data-card-share" />
            <CardState entry={entry} />
            {actions}
          </span>
        </div>
      </div>
    )
  }
}

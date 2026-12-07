import { NativeSkillDistribution } from '../marketplace-detail/NativeSkillDistribution'
import { nativeSkillIdentity } from '../marketplace-detail/nativeSkills'
import { displayName, hasSlugName, hasStoredName, humanize } from './display'
import { Button, SearchInput } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'
import {
  AccessCell,
  SHARING_FIELD,
  AppLink,
  FactList,
  ReadMore,
  RelatedList,
  SHARING_PENDING,
  SidePanelSection,
  StateView,
  StatusMark,
  TagChip,
  type Fact,
  type IndexAside,
  type OverflowMenuItem,
} from '../../patterns'
import { AgentsUseIt, agentsState, alwaysUsedText } from './AgentsUseIt'
import { CatalogAction, Provenance } from './catalog'
import type { ColumnContext } from './columns'
import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import {
  ConnectionSignInSection,
  needsPersonalSignIn,
  type ConnectReturn,
} from './ConnectionSignInSection'
import { KEYS, type LibraryClient } from './api'
import { EntryMark } from './columns'
import { useDebounced } from './FolderRows'
import {
  accessLabel,
  accessProps,
  inReview,
  ownerLine,
  sharingMode,
  type SharingHandlers,
} from './sharing'
import { isFolder, isMovable, type Entry } from './types'
import { UsedBy, usedByText } from './UsedBy'
import { formatAbsolute } from '../../patterns/timeFormat'
import { pluralize } from '../../patterns/pluralize'

export interface DrawerHandlers {
  instanceName: string
  brand: string
  isAdmin: boolean
  api: ApiClient
  arrival: ConnectReturn
  onShare: (entry: Entry) => void
  onMakePrivate: (entry: Entry) => void
  onToggleAgents: (entry: Entry, next: boolean) => void
  catalog?: boolean
  packageTables?: boolean
}

export interface LibraryAsideArgs extends DrawerHandlers {
  entry: Entry | null
  client: LibraryClient
  onClose: () => void
  onMove: (entry: Entry) => void
  onCopyLink: (entry: Entry) => void
}

const addedText = (iso: string | null | undefined) =>
  iso ? formatAbsolute(iso, { dateOnly: true }) : ''

const VERSION_ID = /^v[0-9a-f]{8,}$/i

function detailsText(entry: Entry): string {
  const { page } = entry
  const tags = new Set(page.tags.map((tag) => tag.toLowerCase()))
  const shownElsewhere = needsPersonalSignIn(entry) ? page.status_label : null
  const parts = [page.meta_text, page.file_format, page.ingest_label, page.status_label]
    .flatMap((part) => (part ? part.split(' · ') : []))
    .filter(
      (part) =>
        part !== shownElsewhere &&
        part !== page.marketplace_label &&
        !VERSION_ID.test(part) &&
        !tags.has(part.toLowerCase()),
    )
  return [...new Set(parts)].join(' · ')
}

export function drawerFacts(
  entry: Entry,
  handlers: SharingHandlers & { isAdmin?: boolean },
): Fact[] {
  const { page } = entry
  const admin = Boolean(handlers.isAdmin)
  const access = accessProps(entry, handlers)
  const facts: Array<[string, string | undefined, ReactNode?]> = [
    ['Owner', ownerLine(entry, page.owner_label)],
    [
      'Status',
      inReview(entry) ? SHARING_PENDING : '',
      <StatusMark tone="draft" label={SHARING_PENDING} />,
    ],
    [SHARING_FIELD, accessLabel(entry), <AccessCell {...access} size="panel" />],
    [
      'Used by',
      entry.usedBy ? usedByText(entry.usedBy) : '',
      <UsedBy agents={entry.usedBy ?? []} />,
    ],
    ['Added', addedText(page.added_iso)],
    ['Source', admin ? page.origin_label : ''],
    ['Access', admin && !alwaysUsedText(entry) ? page.requirement_label : ''],
    ['Marketplace', admin ? page.marketplace_label : ''],
    ['Name for agents', hasSlugName(entry) ? entry.name : ''],
    ['File name', hasStoredName(entry) ? entry.name : ''],
    [
      'Tags',
      page.tags.join(', '),
      <span className="tw:flex tw:flex-wrap tw:gap-1.5">
        {page.tags.map((tag) => (
          <TagChip key={tag}>{tag}</TagChip>
        ))}
      </span>,
    ],
    ['Details', detailsText(entry)],
    ['Usage', admin ? page.usage_text : ''],
  ]
  return factList(facts, access)
}

const madeByYou = (entry: Entry) =>
  entry.page.ownership === 'mine' || entry.page.ownership === 'shared_by_me'

function teammates(entry: Entry): string {
  const n = (entry.page.usage?.installed ?? 0) - (entry.page.stack_state === 'in_stack' ? 1 : 0)
  return n > 0 ? pluralize(n, 'teammate') : ''
}

export function catalogFacts(
  entry: Entry,
  handlers: SharingHandlers & { isAdmin?: boolean },
): Fact[] {
  const { page } = entry
  const access = accessProps(entry, handlers)
  const connection = entry.section.key === 'mcp_source'
  const agents = entry.usedBy ?? []
  const facts: Array<[string, string | undefined, ReactNode?]> = [
    [
      'Made by',
      ownerLine(entry, page.owner_label),
      <span className="tw:inline-flex tw:flex-wrap tw:items-center tw:gap-2">
        {ownerLine(entry, page.owner_label)}
        <Provenance entry={entry} />
      </span>,
    ],
    [
      'Status',
      inReview(entry) ? SHARING_PENDING : '',
      <StatusMark tone="draft" label={SHARING_PENDING} />,
    ],
    [
      SHARING_FIELD,
      madeByYou(entry) ? accessLabel(entry) : '',
      <AccessCell {...access} size="panel" />,
    ],
    [
      'Your agents',
      agents.length ? usedByText(agents) : 'None yet',
      agents.length ? (
        <UsedBy agents={agents} />
      ) : (
        <span>
          None yet · <AppLink href="/agents">Attach in Agents</AppLink>
        </span>
      ),
    ],
    ['Used by', connection ? '' : teammates(entry)],
    ['Added', addedText(page.added_iso)],
    ['Name for agents', hasSlugName(entry) ? entry.name : ''],
    ['File name', hasStoredName(entry) ? entry.name : ''],
    [
      'Tags',
      page.tags.join(', '),
      <span className="tw:flex tw:flex-wrap tw:gap-1.5">
        {page.tags.map((tag) => (
          <TagChip key={tag}>{tag}</TagChip>
        ))}
      </span>,
    ],
    ['Details', detailsText(entry)],
  ]
  return factList(facts, access)
}

function factList(
  facts: Array<[string, string | undefined, ReactNode?]>,
  access: ReturnType<typeof accessProps>,
): Fact[] {
  const seen = new Set<string>()
  return facts.flatMap(([label, value, node]) => {
    if (!value || seen.has(value)) return []
    seen.add(value)
    return [
      node === undefined
        ? { label, value }
        : {
            label,
            value: node,
            bare: label === SHARING_FIELD && Boolean(access.onChange || access.menu),
          },
    ]
  })
}

const FIRST_SENTENCE = /^(.+?[.!?])(\s|$)/

const firstSentence = (text: string | null | undefined) => {
  const flat = (text ?? '').replace(/\s+/g, ' ').trim()
  const first = FIRST_SENTENCE.exec(flat)?.[1] ?? flat
  return first.length > 110 ? `${first.slice(0, 107).trimEnd()}…` : first
}

function PluginContents({ entry, client }: { entry: Entry; client: LibraryClient }) {
  const detail = useQuery({
    queryKey: KEYS.plugin(entry.detailPath),
    queryFn: () => client.pluginDetail(entry.detailPath),
  })
  const data = detail.data
  const skills = data?.skills ?? []
  const extras = [
    data?.agents.length ? pluralize(data.agents.length, 'agent', 'agents') : '',
    data?.commands.length ? pluralize(data.commands.length, 'command', 'commands') : '',
    data?.mcps.length ? pluralize(data.mcps.length, 'tool connection', 'tool connections') : '',
  ].filter(Boolean)
  if (detail.isSuccess && data === null) return null
  return (
    <SidePanelSection
      title={data ? `Includes ${pluralize(skills.length, 'skill', 'skills')}` : 'Includes'}
      description={extras.length ? `Also ${extras.join(', ')}.` : undefined}
    >
      {detail.isPending && (
        <StateView state="loading" message="Loading what this plugin includes" />
      )}
      {detail.isError && (
        <StateView
          state="failed"
          message="What this plugin includes could not be loaded."
          action={
            <Button
              type="button"
              variant="secondary"
              size="small"
              onClick={() => void detail.refetch()}
            >
              Try again
            </Button>
          }
        />
      )}
      {data && skills.length > 0 && (
        <RelatedList
          label="Skills in this plugin"
          limit={8}
          items={skills.map((skill) => ({
            href: skill.detail_url ?? entry.detailPath,
            label: humanize(skill.name),
            kind: 'skill' as const,
            meta: firstSentence(skill.description) || undefined,
          }))}
        />
      )}
    </SidePanelSection>
  )
}

const packageSlug = (entry: Entry) => {
  const found = /^\/catalog\/p\/([^/?#]+)/.exec(entry.detailPath)
  return found ? decodeURIComponent(found[1]!) : ''
}

function PackageTables({ entry, api }: { entry: Entry; api: ApiClient }) {
  const slug = packageSlug(entry)
  const detail = useQuery({
    queryKey: ['library', 'package-tables', slug] as const,
    queryFn: () =>
      unwrap(api.GET('/api/data-packages/{slug}/detail', { params: { path: { slug } } })),
    enabled: slug !== '',
    staleTime: 5 * 60_000,
  })
  const tables = detail.data?.tables ?? []
  return (
    <SidePanelSection title={detail.isSuccess ? `Tables · ${tables.length}` : 'Tables'}>
      {detail.isPending && <StateView state="loading" message="Loading tables" />}
      {detail.isError && (
        <StateView
          state="failed"
          message="The tables could not be loaded."
          action={
            <Button
              type="button"
              variant="secondary"
              size="small"
              onClick={() => void detail.refetch()}
            >
              Try again
            </Button>
          }
        />
      )}
      {detail.isSuccess && tables.length === 0 && (
        <StateView state="empty" message="No tables in this package yet." />
      )}
      {tables.length > 0 && (
        <RelatedList
          label="Tables in this package"
          limit={8}
          items={tables.map((t) => ({
            href: `/catalog/t/${encodeURIComponent(t.id)}`,
            label: t.display_name || t.name || t.id,
            kind: 'table' as const,
            meta: typeof t.rows === 'number' ? pluralize(t.rows, 'row') : undefined,
          }))}
        />
      )}
    </SidePanelSection>
  )
}

function FolderFiles({ entry, client }: { entry: Entry; client: LibraryClient }) {
  const [term, setTerm] = useState('')
  const needle = useDebounced(term.trim())
  const files = useQuery({
    queryKey: KEYS.folder(entry.id, needle),
    queryFn: () => client.folderFiles(entry.id, needle),
  })
  const data = files.data
  return (
    <SidePanelSection title="Files">
      <SearchInput
        type="search"
        placeholder="Search file names"
        aria-label={`Search files in ${entry.name}`}
        autoComplete="off"
        value={term}
        disableDebounce
        allowClear
        onValueChange={setTerm}
      />
      {files.isPending && <StateView state="loading" message="Loading files" />}
      {files.isError && (
        <StateView
          state="failed"
          message="The files could not be loaded."
          action={
            <Button
              type="button"
              variant="secondary"
              size="small"
              onClick={() => void files.refetch()}
            >
              Try again
            </Button>
          }
        />
      )}
      {data && data.files.length === 0 && (
        <StateView
          state="nothing_found"
          message={needle ? 'No file matches.' : 'This folder is empty.'}
        />
      )}
      {data && data.files.length > 0 && (
        <RelatedList
          label="Files"
          limit={data.files.length}
          items={data.files.map((file) => ({
            href: file.detail_path,
            label: file.name,
            kind: 'doc' as const,
            meta: file.page.file_format || undefined,
          }))}
        />
      )}
      {data && data.hidden > 0 && (
        <AppLink
          href={`/library/${encodeURIComponent(entry.page.slug)}${needle ? `?q=${encodeURIComponent(needle)}` : ''}#files-section`}
          className="tw:text-sm tw:font-medium"
        >
          Browse all {data.total} files →
        </AppLink>
      )}
    </SidePanelSection>
  )
}

export function libraryAside({
  entry,
  client,
  onClose,
  onMove,
  onCopyLink,
  ...handlers
}: LibraryAsideArgs): IndexAside {
  if (!entry) return { open: false, label: 'Details', onClose, title: '', content: null }
  const { page } = entry
  const mode = sharingMode(entry)
  const agents = agentsState(entry)
  const alwaysUsed = alwaysUsedText(entry)
  const band = entry.section.band_link
  const menu: OverflowMenuItem[] = [{ label: 'Copy link', onSelect: () => onCopyLink(entry) }]
  if (isMovable(entry) && page.ownership !== 'shared_with_me')
    menu.push({ label: 'Move to folder…', onSelect: () => onMove(entry) })
  const catalog = handlers.catalog === true
  const panelCtx = {
    onToggleAgents: handlers.onToggleAgents,
    onDetails: () => undefined,
  } as unknown as ColumnContext
  const tryAsking = page.try_asking?.trim()
  const skill = entry.section.key === 'skill' ? nativeSkillIdentity(entry.detailPath) : null
  return {
    open: true,
    label: 'Details',
    onClose,
    title: displayName(entry),
    subtitle: isFolder(entry) ? 'Folder' : page.type_label,
    lead: <EntryMark entry={entry} size={40} />,
    footer: band ? (
      <Button asChild variant="invisible" size="small">
        <AppLink href={band.href}>{band.label} →</AppLink>
      </Button>
    ) : undefined,
    bar: {
      buttons: (
        <>
          {catalog && entry.section.key !== 'mcp_source' && (
            <CatalogAction entry={entry} ctx={panelCtx} />
          )}
          {mode === 'share' && (
            <Button
              type="button"
              variant="secondary"
              size="small"
              onClick={() => handlers.onShare(entry)}
            >
              Share…
            </Button>
          )}
          {mode === 'make_private' && (
            <Button
              type="button"
              variant="secondary"
              size="small"
              onClick={() => handlers.onMakePrivate(entry)}
            >
              Make private
            </Button>
          )}
        </>
      ),
      menu,
      fullPage: { href: entry.detailPath, label: 'Open' },
    },
    content: (
      <div className="tw:flex tw:flex-col tw:gap-6 tw:py-2">
        {entry.description && <ReadMore lines={4}>{entry.description}</ReadMore>}
        {catalog && entry.section.key === 'plugin' && (
          <PluginContents key={entry.key} entry={entry} client={client} />
        )}
        <FactList
          layout="properties"
          facts={catalog ? catalogFacts(entry, handlers) : drawerFacts(entry, handlers)}
        />
        {skill && <NativeSkillDistribution api={handlers.api} identity={skill} />}
        {catalog && tryAsking && (
          <SidePanelSection
            title="Try asking"
            description={`“${tryAsking}”`}
            end={
              <Button asChild variant="secondary" size="small">
                <AppLink href={`/chat?q=${encodeURIComponent(tryAsking)}`}>Ask now</AppLink>
              </Button>
            }
          />
        )}
        {needsPersonalSignIn(entry) && (
          <ConnectionSignInSection
            key={entry.key}
            entry={entry}
            api={handlers.api}
            brand={handlers.brand}
            isAdmin={handlers.isAdmin}
            arrival={handlers.arrival}
          />
        )}
        {!catalog && alwaysUsed && (
          <SidePanelSection title="Agents use it" description={alwaysUsed} />
        )}
        {!catalog && (agents.mode === 'toggle' || agents.mode === 'locked') && (
          <SidePanelSection
            title="Agents use it"
            description={
              agents.mode === 'toggle'
                ? agents.on
                  ? 'Turn off to remove it from your agents.'
                  : 'Add it and your agents can use it.'
                : page.stack_title
            }
            end={<AgentsUseIt entry={entry} onToggle={handlers.onToggleAgents} />}
          />
        )}
        {isFolder(entry) && <FolderFiles key={entry.key} entry={entry} client={client} />}
        {handlers.packageTables && entry.section.key === 'data_package' && packageSlug(entry) && (
          <PackageTables key={entry.key} entry={entry} api={handlers.api} />
        )}
      </div>
    ),
  }
}

import { displayName, hasSlugName } from './display'
import { Button, SearchInput } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useState, type ReactNode } from 'react'
import {
  AccessCell,
  SHARING_FIELD,
  AppLink,
  FactList,
  KindTile,
  ReadMore,
  RelatedList,
  SHARING_PENDING,
  SidePanelSection,
  StateView,
  StatusLabel,
  TagChip,
  type Fact,
  type IndexAside,
  type OverflowMenuItem,
} from '../../patterns'
import { AgentsUseIt, agentsState, alwaysUsedText } from './AgentsUseIt'
import type { ApiClient } from '../../api/client'
import {
  ConnectionSignInSection,
  needsPersonalSignIn,
  type ConnectReturn,
} from './ConnectionSignInSection'
import { KEYS, type LibraryClient } from './api'
import { glyphOf, toneOf } from './columns'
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

export interface DrawerHandlers {
  instanceName: string
  brand: string
  isAdmin: boolean
  api: ApiClient
  arrival: ConnectReturn
  onShare: (entry: Entry) => void
  onMakePrivate: (entry: Entry) => void
  onToggleAgents: (entry: Entry, next: boolean) => void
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
      <StatusLabel status="warning" label={SHARING_PENDING} size="large" />,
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
        sizing="medium"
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
  return {
    open: true,
    label: 'Details',
    onClose,
    title: displayName(entry),
    subtitle: isFolder(entry) ? 'Folder' : page.type_label,
    lead: <KindTile kind={glyphOf(entry)} tone={toneOf(entry)} size={40} />,
    footer: band ? (
      <Button asChild variant="invisible" size="small">
        <AppLink href={band.href}>{band.label} →</AppLink>
      </Button>
    ) : undefined,
    bar: {
      buttons: (
        <>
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
        <FactList layout="properties" facts={drawerFacts(entry, handlers)} />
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
        {alwaysUsed && <SidePanelSection title="Agents use it" description={alwaysUsed} />}
        {(agents.mode === 'toggle' || agents.mode === 'locked') && (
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
      </div>
    ),
  }
}

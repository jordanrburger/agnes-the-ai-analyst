import { Button, SearchInput } from '@keboola/design'
import { useState } from 'react'
import { ArtifactCover } from './ArtifactCover'
import { AppLink } from './AppLink'
import { IndexBody, type Column, type IndexGroup } from './IndexBody'
import { IndexCardLink } from './IndexCardLink'
import { Note } from './Note'
import type { ViewState } from './StateView'
import './SpaceOverview.css'

export interface SpaceOverviewItem {
  id: string
  title: string
  summary?: string | null
  href: string
  cover?: string | null
}

export interface SpaceOverviewGroup {
  key: string
  label: string
  items: SpaceOverviewItem[]
}

export interface SpaceOverviewProps {
  lede?: string
  layout: 'cards' | 'compact' | 'list'
  groups: SpaceOverviewGroup[]
  state: ViewState | 'ready'
  search: { value: string; onChange: (value: string) => void }
  notice?: string
  more?: { onClick: () => void; busy: boolean }
  markdownHref?: string | null
  /** One line for someone who can change the Space, with the way to change it. */
  editorNote?: { text: string; action: { label: string; onClick: () => void } }
  onOpen?: (item: SpaceOverviewItem) => void
}

const columns: Column<SpaceOverviewItem>[] = [
  {
    id: 'name',
    header: 'Document',
    cell: (item) => (
      <div className="space-overview__name">
        <AppLink href={item.href}>{item.title}</AppLink>
        {item.summary && <span className="index-cell-muted">{item.summary}</span>}
      </div>
    ),
  },
]

function Media({ item }: { item: SpaceOverviewItem }) {
  const [failed, setFailed] = useState(false)
  return item.cover && !failed ? (
    <img
      className="space-overview__cover"
      src={item.cover}
      alt=""
      loading="lazy"
      decoding="async"
      onError={() => setFailed(true)}
    />
  ) : (
    <ArtifactCover title={item.title} kind="page" seed={item.id} />
  )
}

export function SpaceOverview({
  lede = 'Explore the documents in this space.',
  layout,
  groups,
  state,
  search,
  notice,
  more,
  markdownHref,
  editorNote,
  onOpen,
}: SpaceOverviewProps) {
  const rows = groups.flatMap((g) => g.items)
  const indexGroups: IndexGroup<SpaceOverviewItem>[] = groups.map((g) => ({
    key: g.key,
    label: g.label,
    rows: g.items,
  }))
  return (
    <div className="space-overview" data-layout={layout}>
      <div className="space-overview__inner">
        {editorNote && (
          <Note tone="neutral" action={editorNote.action}>
            {editorNote.text}
          </Note>
        )}
        <div className="space-overview__head">
          <p className="space-overview__lede">{lede}</p>
          {markdownHref && (
            <AppLink href={markdownHref} target="_blank" rel="noopener">
              Read as Markdown ↗
            </AppLink>
          )}
        </div>
        {(rows.length > 0 || search.value || more) && (
          <div className="space-overview__search">
            <SearchInput
              aria-label="Filter documents"
              placeholder="Filter documents"
              value={search.value}
              onChange={(event) => search.onChange(event.target.value)}
            />
          </div>
        )}
        <IndexBody<SpaceOverviewItem>
          columns={columns}
          rows={rows}
          rowKey={(item) => item.id}
          state={state}
          sharedCells
          hideLoneHeader
          view={layout === 'list' ? 'table' : 'cards'}
          cardsClassName={`space-overview__cards space-overview__cards--${layout}`}
          groups={indexGroups.length > 1 || indexGroups[0]?.label ? indexGroups : undefined}
          messages={{
            loading: 'Loading the space…',
            empty: 'No documents you can open are in this space yet.',
            nothingFound: 'No documents match. Clear the filter to see the space.',
            failed: 'The space couldn’t be loaded.',
          }}
          onClear={search.value ? () => search.onChange('') : undefined}
          onRowActivate={onOpen}
          card={(item) => (
            <IndexCardLink
              href={item.href}
              title={item.title}
              description={item.summary ?? undefined}
              media={<Media item={item} />}
              mediaHeight={layout === 'compact' ? 88 : undefined}
              onActivate={onOpen ? () => onOpen(item) : undefined}
            />
          )}
        />
        {notice && <Note tone="neutral">{notice}</Note>}
        {more && (
          <div className="space-overview__more">
            <Button variant="secondary" size="small" onClick={more.onClick} isLoading={more.busy}>
              Show more documents
            </Button>
          </div>
        )}
      </div>
    </div>
  )
}

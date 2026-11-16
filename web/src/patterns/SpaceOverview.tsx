import { Button, SearchInput } from '@keboola/design'
import { LockIcon } from '@keboola/design/icons'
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
  coverSrcSet?: string
  meta?: string
  locked?: boolean
}

export interface SpaceOverviewGroup {
  key: string
  label: string
  items: SpaceOverviewItem[]
}

export interface SpaceOverviewProps {
  title: string
  summary?: string | null
  layout: 'cards' | 'compact' | 'list'
  groups: SpaceOverviewGroup[]
  state: ViewState | 'ready'
  search: { value: string; onChange: (value: string) => void }
  notice?: string
  more?: { onClick: () => void; busy: boolean }
  editorNote?: { text: string; action: { label: string; onClick: () => void } }
  onOpen?: (item: SpaceOverviewItem) => void
}

const columns: Column<SpaceOverviewItem>[] = [
  {
    id: 'name',
    header: 'Document',
    cell: (item) => (
      <div className="space-overview__name">
        {item.locked && !item.href ? (
          <span>{item.title}</span>
        ) : (
          <AppLink href={item.href}>{item.title}</AppLink>
        )}
        {item.summary && <span className="index-cell-muted">{item.summary}</span>}
      </div>
    ),
  },
]

function Media({ item }: { item: SpaceOverviewItem }) {
  const [failed, setFailed] = useState(false)
  if (item.locked)
    return (
      <span className="space-overview__locked" aria-hidden>
        <LockIcon size={20} />
      </span>
    )
  return item.cover && !failed ? (
    <img
      className="space-overview__cover"
      src={item.cover}
      srcSet={item.coverSrcSet}
      sizes="(max-width: 640px) 100vw, 33vw"
      width={1200}
      height={630}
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
  title,
  summary,
  layout,
  groups,
  state,
  search,
  notice,
  more,
  editorNote,
  onOpen,
}: SpaceOverviewProps) {
  const rows = groups.flatMap((g) => g.items)
  const locked = rows.filter((item) => item.locked).length
  const total = `${rows.length}${more ? '+' : ''} ${rows.length === 1 && !more ? 'document' : 'documents'}`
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
        <header className="space-overview__head">
          <h2 className="space-overview__title">{title}</h2>
          {summary && <p className="space-overview__summary">{summary}</p>}
          {state === 'ready' && (
            <p className="space-overview__count">
              {locked > 0 ? `${total} · ${locked} you can’t open` : total}
            </p>
          )}
        </header>
        {(rows.length > 8 || search.value || more) && (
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
          card={(item) =>
            item.locked && !item.href ? (
              <div className="space-overview__locked-card">
                <Media item={item} />
                <span className="space-overview__locked-title">{item.title}</span>
                {item.summary && <span className="index-cell-muted">{item.summary}</span>}
              </div>
            ) : (
              <IndexCardLink
                href={item.href}
                title={item.title}
                description={item.summary ?? undefined}
                detail={item.meta}
                media={<Media item={item} />}
                mediaHeight={layout === 'compact' ? 88 : 132}
                mediaFlush
                onActivate={onOpen && !item.locked ? () => onOpen(item) : undefined}
              />
            )
          }
        />
        {notice && <p className="space-overview__notice">{notice}</p>}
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

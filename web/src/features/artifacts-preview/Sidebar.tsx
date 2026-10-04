import { Button } from '@keboola/design'
import { useState, type ReactNode } from 'react'
import type { Collection, Facets, PreviewSearch } from './types'

export const TOP_TOPICS = 8
const MUTED = { color: 'var(--ds-text-secondary)' }

interface SidebarProps {
  collection: Collection
  search: PreviewSearch
  collectionFacets?: Facets
  allFacets?: Facets
  onChange: (patch: Partial<PreviewSearch>) => void
}

function Heading({ children }: { children: ReactNode }) {
  return (
    <h2
      className="tw:mt-5 tw:mb-1 tw:px-2 tw:text-xs tw:font-semibold tw:uppercase tw:tracking-wide"
      style={MUTED}
    >
      {children}
    </h2>
  )
}

interface ItemProps {
  label: string
  count?: number
  active: boolean
  onSelect: () => void
}

function Item({ label, count, active, onSelect }: ItemProps) {
  return (
    <Button
      type="button"
      variant="invisible"
      size="small"
      block
      aria-current={active ? 'true' : undefined}
      className="tw:justify-between"
      style={active ? { background: 'var(--ds-surface-hover)', fontWeight: 600 } : undefined}
      onClick={onSelect}
    >
      <span className="tw:truncate">{label}</span>
      {count !== undefined && (
        <span className="tw:text-xs" style={MUTED}>
          {count}
        </span>
      )}
    </Button>
  )
}

export function Sidebar({
  collection,
  search,
  collectionFacets,
  allFacets,
  onChange,
}: SidebarProps) {
  const [allTopics, setAllTopics] = useState(false)
  const topics = collectionFacets?.topics ?? []
  const shown = allTopics ? topics : topics.slice(0, TOP_TOPICS)
  const labels = collectionFacets?.my_labels ?? []
  const madeByAgents = allFacets?.made_by_my_agents ?? 0
  const go = (view: Collection) =>
    onChange({
      view,
      status: undefined,
      topic: undefined,
      owner: undefined,
      agent: undefined,
      label: undefined,
    })
  const countFor = (view: Collection): number | undefined => {
    if (view === collection) return collectionFacets?.total
    if (view === 'all') return allFacets?.total
    if (view === 'agents') return allFacets?.made_by_my_agents
    return undefined
  }

  return (
    <nav aria-label="Artifact collections" className="tw:flex tw:flex-col tw:gap-0.5">
      <Heading>Library</Heading>
      <Item
        label="All I can see"
        count={countFor('all')}
        active={collection === 'all'}
        onSelect={() => go('all')}
      />
      <Item
        label="My work"
        count={countFor('mine')}
        active={collection === 'mine'}
        onSelect={() => go('mine')}
      />
      <Item
        label="Shared with me"
        count={countFor('shared')}
        active={collection === 'shared'}
        onSelect={() => go('shared')}
      />
      <Item
        label="Watching"
        count={countFor('watching')}
        active={collection === 'watching'}
        onSelect={() => go('watching')}
      />
      {(madeByAgents > 0 || collection === 'agents') && (
        <Item
          label="Made by my agents"
          count={countFor('agents')}
          active={collection === 'agents'}
          onSelect={() => go('agents')}
        />
      )}

      {topics.length > 0 && (
        <>
          <Heading>Topics</Heading>
          {shown.map((t) => (
            <Item
              key={t.topic}
              label={`#${t.topic}`}
              count={t.count}
              active={search.topic === t.topic}
              onSelect={() => onChange({ topic: search.topic === t.topic ? undefined : t.topic })}
            />
          ))}
          {topics.length > TOP_TOPICS && (
            <Button
              type="button"
              variant="invisible"
              size="small"
              block
              onClick={() => setAllTopics((v) => !v)}
            >
              {allTopics ? 'Show fewer topics' : 'Browse all topics'}
            </Button>
          )}
        </>
      )}

      {labels.length > 0 && (
        <>
          <Heading>My labels</Heading>
          {labels.map((l) => (
            <Item
              key={l.tag}
              label={l.tag}
              count={l.count}
              active={search.label === l.tag}
              onSelect={() => onChange({ label: search.label === l.tag ? undefined : l.tag })}
            />
          ))}
        </>
      )}

      <Heading>Trash</Heading>
      <Item label="Trash" active={collection === 'trash'} onSelect={() => go('trash')} />
    </nav>
  )
}

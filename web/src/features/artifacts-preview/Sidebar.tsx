import { Button } from '@keboola/design'
import { useState, type ReactNode } from 'react'
import { WATCH_CHANNELS_PATH } from './api'
import { RADIUS, SIZES, SPACE, T, TYPE, ellipsis } from './styles'
import type { Collection, Facets, PreviewSearch } from './types'

export const TOP_TOPICS = 8
export const DESIGN_SYSTEMS_PATH = '/artifacts/design-systems'

export const COLLECTION_TITLES: Record<Collection, string> = {
  all: 'All I can see',
  mine: 'My work',
  shared: 'Shared with me',
  watching: 'Watching',
  agents: 'Made by my agents',
  instance: 'All on instance',
  trash: 'Trash',
}

export function collectionOptions(
  collection: Collection,
  madeByAgents: number,
  admin: boolean,
): { value: Collection; label: string }[] {
  const values: Collection[] = ['all', 'mine', 'shared', 'watching']
  if (madeByAgents > 0 || collection === 'agents') values.push('agents')
  if (admin || collection === 'instance') values.push('instance')
  values.push('trash')
  return values.map((value) => ({ value, label: COLLECTION_TITLES[value] }))
}

const GLYPHS = {
  all: 'M4 5h16v14H4zM4 10h16M9 10v9',
  mine: 'M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4 20c.8-4 4-6 8-6s7.2 2 8 6',
  shared:
    'M9 11a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM3 19c.6-3.2 3-5 6-5s5.4 1.8 6 5M17 10a2.5 2.5 0 1 0 0-5M17 14c2.4.2 3.6 2 4 5',
  watching:
    'M2 12s3.6-6.5 10-6.5S22 12 22 12s-3.6 6.5-10 6.5S2 12 2 12zM12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z',
  agents:
    'M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8zM18 16l.8 2.2L21 19l-2.2.8L18 22l-.8-2.2L15 19l2.2-.8z',
  instance: 'M4 21V6l8-3 8 3v15M9 21v-5h6v5M8 9h2M14 9h2M8 12.5h2M14 12.5h2',
  topic: 'M9 4 7 20M17 4l-2 16M4 9h16M3 15h16',
  label: 'M12 17a5 5 0 1 0 0-10 5 5 0 0 0 0 10z',
  trash: 'M4 7h16M10 3h4M6 7l1 13h10l1-13M10 11v6M14 11v6',
  watches: 'M6 16v-5a6 6 0 1 1 12 0v5l1.5 2h-15zM10 20.5a2 2 0 0 0 4 0',
  design:
    'M12 3a9 9 0 1 0 0 18c1.2 0 1.8-.8 1.8-1.7 0-1.4-1.1-1.6-1.1-2.8 0-1 .8-1.5 1.8-1.5H17a4 4 0 0 0 4-4c0-4.4-4-8-9-8z',
} as const

type GlyphName = keyof typeof GLYPHS

function Glyph({ name }: { name: GlyphName }) {
  return (
    <svg
      width={14}
      height={14}
      viewBox="0 0 24 24"
      fill={name === 'label' ? 'currentColor' : 'none'}
      stroke="currentColor"
      strokeWidth={2}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      style={{ flex: 'none', color: T.primary }}
    >
      <path d={GLYPHS[name]} />
    </svg>
  )
}

function Heading({ children }: { children: ReactNode }) {
  return (
    <h2
      style={{
        ...TYPE.sectionLabel,
        margin: `${SPACE.lg}px 0 ${SPACE.xs}px`,
        padding: `0 ${SPACE.sm}px`,
      }}
    >
      {children}
    </h2>
  )
}

function itemStyle(active: boolean) {
  return {
    height: SIZES.sidebarItem,
    justifyContent: 'flex-start',
    gap: SPACE.sm,
    padding: `0 ${SPACE.sm}px`,
    borderRadius: RADIUS.item,
    textAlign: 'left',
    fontSize: 13,
    lineHeight: '18px',
    fontWeight: active ? 600 : 400,
    color: T.text,
    background: active ? T.primaryLight : 'transparent',
  } as const
}

interface ItemProps {
  label: string
  glyph: GlyphName
  count?: number
  active: boolean
  onSelect: () => void
}

function Item({ label, glyph, count, active, onSelect }: ItemProps) {
  return (
    <Button
      type="button"
      variant="invisible"
      size="small"
      block
      aria-current={active ? 'true' : undefined}
      style={itemStyle(active)}
      onClick={onSelect}
    >
      <Glyph name={glyph} />
      <span style={{ ...ellipsis, flex: 1, textAlign: 'left' }}>{label}</span>
      {count !== undefined && (
        <span style={{ ...TYPE.meta, flex: 'none', fontWeight: 400 }}>{count}</span>
      )}
    </Button>
  )
}

function LinkItem({ label, glyph, href }: { label: string; glyph: GlyphName; href: string }) {
  return (
    <Button asChild variant="invisible" size="small" block style={itemStyle(false)}>
      <a href={href}>
        <Glyph name={glyph} />
        <span style={{ ...ellipsis, flex: 1, textAlign: 'left' }}>{label}</span>
      </a>
    </Button>
  )
}

interface SidebarProps {
  collection: Collection
  search: PreviewSearch
  collectionFacets?: Facets
  allFacets?: Facets
  currentUserId?: string | null
  admin?: boolean
  onChange: (patch: Partial<PreviewSearch>) => void
}

export function Sidebar({
  collection,
  search,
  collectionFacets,
  allFacets,
  currentUserId = null,
  admin = false,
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
    if (!allFacets || !currentUserId || (view !== 'mine' && view !== 'shared')) return undefined
    const mine = allFacets.owners.find((o) => o.user_id === currentUserId)?.count ?? 0
    return view === 'mine' ? mine : allFacets.total - mine
  }
  const glyphs: Record<string, GlyphName> = {
    all: 'all',
    mine: 'mine',
    shared: 'shared',
    watching: 'watching',
    agents: 'agents',
    instance: 'instance',
  }

  return (
    <nav
      aria-label="Artifact collections"
      style={{ display: 'flex', flexDirection: 'column', gap: 2, minHeight: '100%' }}
    >
      <Heading>Library</Heading>
      {collectionOptions(collection, madeByAgents, admin)
        .filter((o) => o.value !== 'trash')
        .map((o) => (
          <Item
            key={o.value}
            label={o.label}
            glyph={glyphs[o.value] ?? 'all'}
            count={countFor(o.value)}
            active={collection === o.value}
            onSelect={() => go(o.value)}
          />
        ))}

      {topics.length > 0 && (
        <>
          <Heading>Topics</Heading>
          {shown.map((t) => (
            <Item
              key={t.topic}
              label={t.topic}
              glyph="topic"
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
              style={{ ...itemStyle(false), color: T.link }}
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
              glyph="label"
              count={l.count}
              active={search.label === l.tag}
              onSelect={() => onChange({ label: search.label === l.tag ? undefined : l.tag })}
            />
          ))}
        </>
      )}

      <div
        style={{
          marginTop: 'auto',
          paddingTop: SPACE.lg,
          display: 'flex',
          flexDirection: 'column',
          gap: 2,
        }}
      >
        <Item
          label="Trash"
          glyph="trash"
          active={collection === 'trash'}
          onSelect={() => go('trash')}
        />
        <LinkItem label="My watches" glyph="watches" href={WATCH_CHANNELS_PATH} />
        <LinkItem label="Design systems" glyph="design" href={DESIGN_SYSTEMS_PATH} />
      </div>
    </nav>
  )
}

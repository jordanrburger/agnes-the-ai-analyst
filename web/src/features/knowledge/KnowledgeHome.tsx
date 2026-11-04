import { SearchInput } from '@keboola/design'
import { useNavigate } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useMemo, useState, type ReactNode } from 'react'
import { KEYS, libraryApi } from '../library/api'
import { KNOWLEDGE_KEYS, knowledgeApi, type KnowledgeOverview } from '../library/knowledge'
import { entriesOf, type Entry } from '../library/types'
import type { ApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import {
  AppLink,
  KnowledgeMap,
  KnowledgeMapExplorer,
  type KnowledgeMapView,
  ListRow,
  StateView,
  StatusMark,
  foldText,
  matchesAllTerms,
  momentText,
  useNarrow,
  type KnowledgeMapGroup,
  type KnowledgeMapLink,
  type KnowledgeMapNode,
} from '../../patterns'
import { DisplayMenu } from '../../patterns/DisplayMenu'
import { KindTile } from '../../patterns/KindTile'
import { askAgnes } from '../../patterns/askHandoff'
import { knowledgeStatus } from './KnowledgeStatus'
import { useReviewItems } from './reviewItems'
import { knowledgePath } from './tabs'
import { NO_OWNER_FLAG, familyLine, topicFlags, topicHref, type Topic } from './topics'
import { topicItemKey } from './TopicItemPanel'
import { topicMark } from './topicParts'
import { useTopics } from './useTopics'
import { pluralWord, pluralize } from '../../patterns/pluralize'

const RECENT = 8
const SOURCE_SECTIONS = new Set(['data_package', 'recipe', 'files'])
const DATA_SECTIONS = new Set(['data_package'])
const MAP_KEY = 'knowledge-map-layers'

const searchText = (t: Topic) =>
  [
    t.name,
    ...t.aliases,
    t.area ?? '',
    ...t.definitions.flatMap((d) => [d.summary, d.glossary?.text ?? '']),
    ...t.decisions.flatMap((d) => [d.title, d.summary]),
    ...t.memory.flatMap((m) => [m.title, m.statement]),
    ...t.answers.map((a) => a.name),
  ]
    .map(foldText)
    .join(' ')

function lead(t: Topic): string {
  return leadText(t).replace(/\.\s*$/, '')
}

function leadText(t: Topic): string {
  if (t.family) return familyLine(t)
  if (t.agentsUse) return t.agentsUse.text
  const def = t.definitions[0]
  if (def) return def.glossary?.text || def.summary
  return t.decisions[0]?.summary ?? t.memory[0]?.statement ?? ''
}

export function KnowledgeHomeBody({
  api,
  bootstrap,
}: {
  api: ApiClient
  bootstrap: Pick<Bootstrap, 'switches' | 'user'>
}) {
  const data = useTopics(api, bootstrap, true)
  const { topics, pending, failed, role } = data
  const review = useReviewItems()
  const [q, setQ] = useState('')
  const terms = q.trim()
  const library = useQuery({
    queryKey: KEYS.page(),
    queryFn: () => libraryApi(api).page(),
    staleTime: 5 * 60_000,
    enabled: terms !== '',
  })
  const sources = useMemo<Entry[]>(() => {
    if (!terms || !library.data) return []
    return library.data.sections
      .filter((section) => SOURCE_SECTIONS.has(section.key))
      .flatMap(entriesOf)
      .filter((entry) => !entry.parentKey)
      .filter((entry) =>
        matchesAllTerms([entry.name, entry.description].map(foldText).join(' '), terms),
      )
      .slice(0, 6)
  }, [library.data, terms])
  const curator = bootstrap.user.is_admin === true || (role !== null && role !== 'member')
  const ranked = useMemo((): { t: Topic; r: number }[] => {
    if (!terms) return []
    const needle = foldText(terms)
    const rank = (t: Topic) => {
      const name = foldText(t.name)
      if (name === needle || name.startsWith(needle)) return 0
      if (t.aliases.some((a) => foldText(a).startsWith(needle))) return 1
      if (name.includes(needle)) return 2
      if (t.aliases.some((a) => foldText(a).includes(needle))) return 3
      return 4
    }
    return topics
      .filter((t) => matchesAllTerms(searchText(t), terms))
      .map((t) => ({ t, r: rank(t) }))
      .sort((a, b) => a.r - b.r)
  }, [topics, terms])
  const recent = useMemo(() => {
    const topicOf = new Map<string, Topic>()
    for (const t of topics) {
      for (const d of t.definitions) topicOf.set(topicItemKey.definition(d.key), t)
      for (const d of t.decisions) topicOf.set(topicItemKey.decision(d.decision!.id), t)
      for (const m of t.memory) topicOf.set(topicItemKey.memory(m.item.id), t)
    }
    const rows: { key: string; title: string; what: string; when: string; topic?: Topic }[] = []
    for (const d of data.decisionRows)
      if (d.decision && d.when)
        rows.push({
          key: `d:${d.decision.id}`,
          title: d.title,
          what: d.decision.binding ? 'Decision agreed' : 'Decision recorded',
          when: d.when,
          topic: topicOf.get(topicItemKey.decision(d.decision.id)),
        })
    for (const m of data.memoryRows)
      if (m.when && m.item.state === 'active')
        rows.push({
          key: `m:${m.item.id}`,
          title: m.title,
          what: 'Agnes learned',
          when: m.when,
          topic: topicOf.get(topicItemKey.memory(m.item.id)),
        })
    for (const d of data.definitionRows)
      if (d.updated)
        rows.push({
          key: `f:${d.key}`,
          title: d.name,
          what: d.review === 'agreed' ? 'Definition agreed' : 'Definition changed',
          when: d.updated,
          topic: topicOf.get(topicItemKey.definition(d.key)),
        })
    return rows
      .filter((r) => r.topic)
      .sort((a, b) => Date.parse(b.when) - Date.parse(a.when))
      .slice(0, RECENT)
  }, [topics, data.decisionRows, data.memoryRows, data.definitionRows])
  const needsCount = review.pending ? 0 : review.items.length
  const pinned = ranked[0] && ranked[0].r <= 1 ? ranked[0].t : undefined
  const found = ranked.map(({ t }) => t).filter((t) => t !== pinned)
  if (failed)
    return (
      <StateView state="failed" message="Knowledge couldn’t load. Reload the page to try again." />
    )

  return (
    <div className="khome">
      <form
        className="khome__search"
        role="search"
        onSubmit={(e) => {
          e.preventDefault()
          if (terms) askAgnes(terms)
        }}
      >
        <SearchInput
          aria-label="Search Knowledge"
          placeholder={
            pending
              ? 'Search topics, decisions and data'
              : `Search ${topics.length} topics, decisions and data`
          }
          value={q}
          onChange={(e) => setQ(e.target.value)}
        />
        {terms ? <p className="khome__tip">Press Enter to ask Agnes instead.</p> : null}
      </form>

      {terms ? (
        <SearchResults
          terms={terms}
          pending={pending}
          pinned={pinned}
          found={found}
          sources={sources}
        />
      ) : (
        <>
          {needsCount > 0 ? (
            <AppLink href="/knowledge/review" className="khome__needs">
              <span className="knowledge-issue__mark" data-why="you" aria-hidden="true">
                !
              </span>
              <span>
                <strong>
                  {`${pluralize(needsCount, 'item')} ${pluralWord(needsCount, 'needs', 'need')} you`}
                </strong>
                <span>Conflicts, decisions and questions</span>
              </span>
              <span className="khome__go">Review</span>
            </AppLink>
          ) : null}

          <div className={curator ? 'khome__split' : undefined}>
            <section className="khome__section" aria-labelledby="khome-recent">
              <div className="khome__head">
                <h2 id="khome-recent">Recently changed</h2>
              </div>
              {pending ? (
                <StateView state="loading" message="Gathering changes" />
              ) : recent.length === 0 ? (
                <p className="knowledge-home__calm">Nothing has changed recently.</p>
              ) : (
                <div className="kreview__list">
                  {recent.map((r) => (
                    <ListRow
                      key={r.key}
                      href={topicHref(r.topic!.id)}
                      title={r.title}
                      sub={`${r.what} · ${r.topic!.name}`}
                      clamp={1}
                      meta={momentText(r.when)}
                    />
                  ))}
                </div>
              )}
            </section>
            {curator ? <Health topics={topics} pending={pending} /> : null}
          </div>
        </>
      )}
    </div>
  )
}

function Health({ topics, pending }: { topics: readonly Topic[]; pending: boolean }) {
  const total = topics.length
  const by = (state: Topic['state']) => topics.filter((t) => t.state === state).length
  const parts = [
    { key: 'agreed', label: 'Agreed', n: by('agreed') },
    { key: 'waiting', label: 'Waiting', n: by('waiting') },
    { key: 'not_reviewed', label: 'Not reviewed', n: by('not_reviewed') },
    { key: 'conflict', label: 'Conflict', n: by('conflict') },
  ]
  const agreed = parts[0]!.n
  const ownerless = topics.filter((t) => topicFlags(t).includes(NO_OWNER_FLAG)).length
  const topicsHref = knowledgePath('topics')
  return (
    <section className="khome__section" aria-labelledby="khome-health">
      <div className="khome__head">
        <h2 id="khome-health">Health</h2>
      </div>
      <div className="khome__card">
        {pending ? (
          <StateView state="loading" message="Counting" />
        ) : (
          <div className="knowledge-coverage">
            <p className="knowledge-coverage__big">
              <strong>{agreed}</strong> of {total} topics agreed
            </p>
            <span
              className="knowledge-coverage__bar"
              role="img"
              aria-label={`${agreed} of ${total} agreed`}
            >
              {parts.map((p) =>
                p.n > 0 ? <span key={p.key} data-part={p.key} style={{ flexGrow: p.n }} /> : null,
              )}
            </span>
            <ul className="knowledge-coverage__list">
              {parts.map((p) => (
                <li key={p.key}>
                  <AppLink href={`${topicsHref}?status=${encodeURIComponent(p.label)}`}>
                    <span
                      className="knowledge-coverage__dot"
                      data-part={p.key}
                      aria-hidden="true"
                    />
                    <span>{p.label}</span>
                    <span className="knowledge-coverage__n">{p.n}</span>
                  </AppLink>
                </li>
              ))}
              <li>
                <AppLink href={`${topicsHref}?flag=${encodeURIComponent(NO_OWNER_FLAG)}`}>
                  <span className="knowledge-coverage__dot" data-part="owner" aria-hidden="true" />
                  <span>Without an owner</span>
                  <span className="knowledge-coverage__n">{ownerless}</span>
                </AppLink>
              </li>
            </ul>
          </div>
        )}
      </div>
    </section>
  )
}

function TopicRow({ topic: t }: { topic: Topic }) {
  const mark = topicMark(t)
  return (
    <ListRow
      href={topicHref(t.id)}
      mark={<KindTile kind="library" size={28} />}
      title={t.name}
      sub={lead(t)}
      clamp={1}
      meta={t.area ?? undefined}
      trailing={mark ? <StatusMark {...knowledgeStatus(mark)} /> : undefined}
    />
  )
}

function SearchResults({
  terms,
  pending,
  pinned,
  found,
  sources,
}: {
  terms: string
  pending: boolean
  pinned: Topic | undefined
  found: Topic[]
  sources: Entry[]
}) {
  const use = pinned?.agentsUse
  const pinnedMark = pinned ? topicMark(pinned) : null
  let pinnedFrom: ReactNode = null
  if (pinned)
    pinnedFrom = pinned.family
      ? 'Related measures'
      : use
        ? use.agreed
          ? 'What agents use'
          : 'What agents use · Not agreed yet'
        : 'Nothing is agreed yet'
  return (
    <>
      {pinned ? (
        <AppLink
          href={topicHref(pinned.id)}
          className="knowledge-home__pinned"
          data-agreed={use?.agreed ? '' : undefined}
        >
          <span className="knowledge-topic__head">
            <span className="knowledge-topic__name">{pinned.name}</span>
            {pinnedMark ? <StatusMark {...knowledgeStatus(pinnedMark)} /> : null}
          </span>
          <span className="knowledge-home__pinned-text">{lead(pinned)}</span>
          <span className="knowledge-home__pinned-from">{pinnedFrom} · Open the topic →</span>
        </AppLink>
      ) : null}
      <section className="khome__section" aria-labelledby="khome-found">
        <div className="khome__head">
          <h2 id="khome-found">{pinned ? 'More topics' : 'Topics'}</h2>
        </div>
        {pending ? (
          <StateView state="loading" message="Searching" />
        ) : found.length === 0 ? (
          <p className="knowledge-home__calm">
            {pinned
              ? 'No other topic matches.'
              : 'No topic matches. Press Enter to ask Agnes instead.'}
          </p>
        ) : (
          <div className="kreview__list">
            {found.slice(0, 9).map((t) => (
              <TopicRow key={t.id} topic={t} />
            ))}
          </div>
        )}
      </section>
      {sources.length > 0 ? (
        <section className="khome__section" aria-labelledby="khome-sources">
          <div className="khome__head">
            <h2 id="khome-sources">Data and documents</h2>
          </div>
          <div className="kreview__list">
            {sources.map((entry) => (
              <ListRow
                key={entry.key}
                href={`/library?sel=${encodeURIComponent(entry.key)}`}
                mark={
                  <KindTile
                    kind={DATA_SECTIONS.has(entry.section.key) ? 'data' : 'folder'}
                    size={28}
                  />
                }
                title={entry.name}
                sub={[entry.section.label, entry.description].filter(Boolean).join(' · ')}
                clamp={1}
                meta={
                  entry.page.added_iso ? `Added ${momentText(entry.page.added_iso)}` : undefined
                }
              />
            ))}
          </div>
        </section>
      ) : null}
      <p className="knowledge-home__elsewhere">
        Also look in{' '}
        <AppLink href={`/knowledge/all?q=${encodeURIComponent(terms)}`}>All knowledge</AppLink>, or
        press Enter to ask Agnes.
      </p>
    </>
  )
}

type ColorBy = 'kind' | 'area' | 'status'
interface MapPrefs {
  colorBy: ColorBy
  shown: string[]
}
const MAP_DEFAULT: MapPrefs = { colorBy: 'kind', shown: ['data', 'loose', 'documents'] }

function readPrefs(): MapPrefs {
  try {
    const raw = JSON.parse(localStorage.getItem(MAP_KEY) ?? 'null') as Partial<MapPrefs> | null
    if (!raw) return MAP_DEFAULT
    const colorBy = ['kind', 'area', 'status'].includes(raw.colorBy ?? '')
      ? (raw.colorBy as ColorBy)
      : MAP_DEFAULT.colorBy
    return { colorBy, shown: Array.isArray(raw.shown) ? raw.shown : MAP_DEFAULT.shown }
  } catch {
    return MAP_DEFAULT
  }
}

const VIEW_KEY = 'library-knowledge-map-view'

function readView(): KnowledgeMapView {
  try {
    return localStorage.getItem(VIEW_KEY) === '3d' ? '3d' : '2d'
  } catch {
    return '2d'
  }
}

function writeView(view: KnowledgeMapView) {
  try {
    localStorage.setItem(VIEW_KEY, view)
  } catch {
    return
  }
}

function writePrefs(prefs: MapPrefs) {
  try {
    localStorage.setItem(MAP_KEY, JSON.stringify(prefs))
  } catch {
    return
  }
}

const STATUS_GROUPS: { key: Topic['state']; label: string }[] = [
  { key: 'agreed', label: 'Agreed' },
  { key: 'waiting', label: 'Waiting' },
  { key: 'not_reviewed', label: 'Not reviewed' },
  { key: 'conflict', label: 'Conflict' },
]

function useMapData(
  topics: readonly Topic[],
  usedFor: ReturnType<typeof useTopics>['usedFor'],
  prefs: MapPrefs,
  graph: KnowledgeOverview | undefined,
) {
  return useMemo(() => {
    const showData = prefs.shown.includes('data')
    const showLoose = prefs.shown.includes('loose')
    const links: KnowledgeMapLink[] = []
    const packages = new Map<string, string>()
    const linked = new Set<string>()
    for (const t of topics)
      for (const def of t.definitions)
        for (const p of usedFor(def)) {
          packages.set(p.slug, p.name)
          linked.add(t.id)
          if (showData)
            links.push({ source: `topic:${t.id}`, target: `pkg:${p.slug}`, label: 'uses' })
        }
    for (const t of topics)
      for (const r of t.related)
        if (t.id < r)
          links.push({ source: `topic:${t.id}`, target: `topic:${r}`, label: 'related' })
    const shownTopics = topics.filter(
      (t) => showLoose || linked.has(t.id) || t.state === 'conflict',
    )
    const groupOf = (t: Topic) =>
      prefs.colorBy === 'area'
        ? `area:${t.area ?? '—'}`
        : prefs.colorBy === 'status'
          ? `status:${t.state}`
          : 'topic'
    const nodes: KnowledgeMapNode[] = shownTopics.map((t) => ({
      id: `topic:${t.id}`,
      label: t.name,
      group: groupOf(t),
      weight: 2 + t.size,
    }))
    if (showData)
      for (const [slug, name] of packages)
        nodes.push({ id: `pkg:${slug}`, label: name, group: 'data', weight: 2 })
    const count = (key: string) => nodes.filter((n) => n.group === key).length
    const topicGroups: KnowledgeMapGroup[] =
      prefs.colorBy === 'area'
        ? [...new Set(shownTopics.map((t) => t.area ?? '—'))]
            .sort((a, b) => Number(a === '—') - Number(b === '—') || a.localeCompare(b))
            .map((a) => ({
              key: `area:${a}`,
              label: a === '—' ? 'No subject' : a,
              count: count(`area:${a}`),
            }))
        : prefs.colorBy === 'status'
          ? STATUS_GROUPS.map((s) => ({
              key: `status:${s.key}`,
              label: s.label,
              count: count(`status:${s.key}`),
            }))
          : [{ key: 'topic', label: 'Topics', one: 'Topic', count: shownTopics.length }]
    const dataGroups: KnowledgeMapGroup[] = showData
      ? [{ key: 'data', label: 'Data packages', one: 'Data package', count: packages.size }]
      : []
    const docGroups: KnowledgeMapGroup[] = []
    if (prefs.shown.includes('documents') && graph) {
      const byName = new Map<string, string>()
      for (const t of shownTopics)
        for (const name of [t.name, ...t.aliases]) byName.set(foldText(name), `topic:${t.id}`)
      for (const n of graph.nodes) {
        nodes.push({ ...n, id: `ent:${n.id}`, group: `ent:${n.group}` })
        const topic = byName.get(foldText(n.label))
        if (topic) links.push({ source: topic, target: `ent:${n.id}`, label: 'found in documents' })
      }
      for (const l of graph.links)
        links.push({ ...l, source: `ent:${l.source}`, target: `ent:${l.target}` })
      for (const g of graph.groups) {
        const shownCount = count(`ent:${g.key}`)
        if (shownCount > 0) docGroups.push({ ...g, key: `ent:${g.key}`, count: shownCount })
      }
    }
    const groups = [
      ...(prefs.colorBy === 'kind'
        ? [...topicGroups, ...dataGroups]
        : [...dataGroups, ...topicGroups]),
      ...docGroups,
    ]
    const nodeIds = new Set(nodes.map((n) => n.id))
    return {
      nodes,
      links: links.filter((l) => nodeIds.has(l.source) && nodeIds.has(l.target)),
      groups,
      shown: shownTopics.length,
      documents: nodes.length - shownTopics.length - (showData ? packages.size : 0),
    }
  }, [topics, usedFor, prefs, graph])
}

export function KnowledgeMapBody({
  api,
  bootstrap,
}: {
  api: ApiClient
  bootstrap: Pick<Bootstrap, 'switches' | 'user'>
}) {
  const navigate = useNavigate()
  const { topics, pending, failed, usedFor } = useTopics(api, bootstrap, true)
  const [prefs, setPrefs] = useState<MapPrefs>(readPrefs)
  const narrow = useNarrow()
  const graph = useQuery({
    queryKey: KNOWLEDGE_KEYS.overview,
    queryFn: () => knowledgeApi(api).overview(),
    enabled: bootstrap.switches?.knowledge === true,
    staleTime: 60_000,
  })
  const map = useMapData(topics, usedFor, prefs, graph.data)
  const [full, setFull] = useState(false)
  const [view, setView] = useState<KnowledgeMapView>(readView)
  const chooseView = (next: KnowledgeMapView) => {
    setView(next)
    writeView(next)
  }
  const openNode = (id: string | null) => {
    if (!id) return
    if (id.startsWith('topic:')) void navigate({ href: topicHref(id.slice(6)) })
    else if (id.startsWith('pkg:')) {
      const name = map.nodes.find((n) => n.id === id)?.label ?? ''
      void navigate({ href: `/library?view=data&q=${encodeURIComponent(name)}` })
    } else if (id.startsWith('ent:'))
      void navigate({ href: `/library?map=open&entity=${encodeURIComponent(id.slice(4))}` })
  }
  const changePrefs = (updated: MapPrefs) => {
    setPrefs(updated)
    writePrefs(updated)
  }
  if (failed)
    return (
      <StateView state="failed" message="The map couldn’t load. Reload the page to try again." />
    )
  return (
    <div className="khome">
      <div className="khome__maptools">
        <span className="khome__tip">
          {pending
            ? 'Gathering topics'
            : map.shown < topics.length && !prefs.shown.includes('loose')
              ? `${map.shown} of ${topics.length} topics · ${topics.length - map.shown} without data hidden`
              : `${map.shown} topics`}
          {map.documents > 0 ? ` · ${pluralize(map.documents, 'thing')} from documents` : ''}
        </span>
        <span className="khome__maptools-actions">
          <DisplayMenu
            compact={narrow}
            grouping={{
              label: 'Colour by',
              items: [
                { value: 'kind', label: 'Type' },
                { value: 'area', label: 'Subject' },
                { value: 'status', label: 'Status' },
              ],
              value: prefs.colorBy,
              onChange: (next) => changePrefs({ ...prefs, colorBy: next as ColorBy }),
            }}
            fields={{
              label: 'Show',
              items: [
                { key: 'data', label: 'Data packages' },
                { key: 'loose', label: 'Topics that use no data' },
                { key: 'documents', label: 'People, clients and projects from documents' },
              ],
              shown: prefs.shown,
              onChange: (shown) => changePrefs({ ...prefs, shown }),
            }}
            changed={
              prefs.colorBy !== MAP_DEFAULT.colorBy ||
              prefs.shown.join() !== MAP_DEFAULT.shown.join()
            }
            onReset={() => changePrefs(MAP_DEFAULT)}
          />
        </span>
      </div>
      <KnowledgeMap
        label="Map of topics and the data they use"
        loading={pending || (prefs.shown.includes('documents') && graph.isLoading)}
        nodes={map.nodes}
        links={map.links}
        groups={map.groups}
        onSelect={openNode}
        onExplore={() => setFull(true)}
        view={view}
        onViewChange={chooseView}
        height={narrow ? 360 : 560}
        legend
      />
      <KnowledgeMapExplorer
        open={full}
        onClose={() => setFull(false)}
        title="Knowledge map"
        searchPlaceholder="Find a topic, person, client or project"
        meta={
          map.documents > 0
            ? `${pluralize(map.shown, 'topic')} · ${pluralize(map.documents, 'thing')} from documents`
            : pluralize(map.shown, 'topic')
        }
        label="Map of topics and the data they use"
        nodes={map.nodes}
        links={map.links}
        groups={map.groups}
        onSelect={openNode}
        view={view}
        onViewChange={chooseView}
      />
    </div>
  )
}

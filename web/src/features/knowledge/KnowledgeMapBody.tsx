import { useNavigate } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { KNOWLEDGE_KEYS, knowledgeApi, type KnowledgeOverview } from '../library/knowledge'
import type { ApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import {
  KnowledgeMap,
  KnowledgeMapExplorer,
  type KnowledgeMapView,
  StateView,
  foldText,
  useNarrow,
  type KnowledgeMapGroup,
  type KnowledgeMapLink,
  type KnowledgeMapNode,
} from '../../patterns'
import { DisplayMenu } from '../../patterns/DisplayMenu'
import { topicHref, type Topic } from './topics'
import { useTopics } from './useTopics'
import { pluralize } from '../../patterns/pluralize'

const MAP_KEY = 'knowledge-map-layers'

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
        title="Brain map"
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

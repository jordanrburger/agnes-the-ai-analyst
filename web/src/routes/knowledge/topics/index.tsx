import { knowledgeNav } from '../../../features/knowledge/KnowledgeNav'
import { createFileRoute } from '@tanstack/react-router'
import { useMemo, useState } from 'react'
import {
  IndexPage,
  ResourceName,
  foldText,
  type Column,
  type Facet,
  type FacetSelection,
} from '../../../patterns'
import {
  HIDE_BELOW,
  StackedStatus,
  WIDTH,
  statusColumn,
  textColumn,
} from '../../../features/knowledge/columns'
import { knowledgeHeader } from '../../../features/knowledge/tabs'
import { topicMark } from '../../../features/knowledge/topicParts'
import { NO_AREA } from '../../../features/knowledge/TopicPage'
import { familyLine, topicFlags, topicHref, type Topic } from '../../../features/knowledge/topics'
import { useTopics } from '../../../features/knowledge/useTopics'
import { pluralize } from '../../../patterns/pluralize'
import { useValidatedSearch } from '../../../useValidatedSearch'

interface TopicsSearch {
  q?: string
  status?: string
  flag?: string
  area?: string
}

const str = (value: unknown) => (typeof value === 'string' && value !== '' ? value : undefined)

export const Route = createFileRoute('/knowledge/topics/')({
  validateSearch: (raw: Record<string, unknown>): TopicsSearch => {
    const q = str(raw.q)
    const status = str(raw.status)
    const flag = str(raw.flag)
    const area = str(raw.area)
    return {
      ...(q ? { q } : {}),
      ...(status ? { status } : {}),
      ...(flag ? { flag } : {}),
      ...(area ? { area } : {}),
    }
  },
  component: TopicsRoute,
})

function itemsLine(t: Topic): string {
  const n = t.definitions.length + t.decisions.length + t.memory.length + t.answers.length
  return pluralize(n, 'item')
}

function lead(t: Topic): string {
  if (t.family) return familyLine(t)
  return (
    t.agentsUse?.text ??
    t.definitions[0]?.glossary?.text ??
    t.definitions[0]?.summary ??
    t.decisions[0]?.summary ??
    t.memory[0]?.statement ??
    ''
  )
}

const COLUMNS: Column<Topic>[] = [
  {
    id: 'name',
    header: 'Topic',
    className: 'tw:w-full',
    cell: (t) => {
      const text = lead(t)
      return (
        <ResourceName
          kind="library"
          tone="library"
          title={t.name}
          href={topicHref(t.id)}
          meta={text ? <span title={text}>{text}</span> : undefined}
          detail={<StackedStatus mark={topicMark(t)} />}
        />
      )
    },
  },
  textColumn('area', 'Domain', (t: Topic) => t.area ?? NO_AREA, WIDTH.kind, HIDE_BELOW.kind),
  statusColumn((t: Topic) => topicMark(t), null),
  textColumn('items', 'Items', itemsLine, WIDTH.updated, HIDE_BELOW.updated),
]

const FACETS: Facet<Topic>[] = [
  { key: 'area', label: 'Domain', values: (t) => [t.area ?? NO_AREA] },
  { key: 'status', label: 'Status', values: (t) => [topicMark(t)?.label ?? 'Not reviewed'] },
  { key: 'flag', label: 'Attention', values: topicFlags },
]

function TopicsRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const search = useValidatedSearch(Route)
  const [selection, setSelection] = useState<FacetSelection>(() => ({
    ...(search.status ? { status: [search.status] } : {}),
    ...(search.flag ? { flag: [search.flag] } : {}),
    ...(search.area ? { area: [search.area] } : {}),
  }))
  const navigate = Route.useNavigate()
  const { topics, pending, failed } = useTopics(api, bootstrap)
  const rows = useMemo(() => [...topics].sort((a, b) => a.name.localeCompare(b.name)), [topics])
  return (
    <IndexPage
      header={knowledgeHeader('topics')}
      nav={knowledgeNav(api, bootstrap)}
      chrome="full"
      search={{
        label: 'Search topics',
        placeholder: 'Search topics',
        value: search.q ?? '',
        onChange: (q) =>
          void navigate({
            search: q.trim() === '' ? {} : { q },
            replace: true,
            resetScroll: false,
          }),
        searchText: (t: Topic) => [t.name, ...t.aliases, t.area ?? '', lead(t)].map(foldText),
      }}
      facets={{
        label: 'Filter topics',
        list: FACETS,
        selection,
        noun: 'topic',
        onChange: setSelection,
      }}
      aside={{ open: false, label: 'Topic', onClose: () => undefined, title: '', content: null }}
      query={{ data: pending ? undefined : rows, isPending: pending, isError: failed, error: null }}
      body={{
        columns: COLUMNS,
        rowKey: (t: Topic) => t.id,
        onRowActivate: (t: Topic) => void navigate({ href: topicHref(t.id) }),
        sharedCells: true,
        messages: {
          loading: 'Gathering topics',
          empty: {
            title: 'No topics yet',
            message: 'Topics appear as you agree on definitions and decisions.',
          },
          failed: 'Topics could not load. Reload the page to try again.',
        },
      }}
    />
  )
}

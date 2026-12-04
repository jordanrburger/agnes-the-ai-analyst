import { knowledgeNav, subjectSlug } from '../../../features/knowledge/KnowledgeNav'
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
import { KnowledgeHelp } from '../../../features/knowledge/KnowledgeHelp'
import { ApiError } from '../../../api/errors'
import { topicMark } from '../../../features/knowledge/topicParts'
import { familyLine, topicFlags, topicHref, type Topic } from '../../../features/knowledge/topics'
import { useTopics } from '../../../features/knowledge/useTopics'
import { formatPercent } from '../../../patterns/numberFormat'
import { pluralize } from '../../../patterns/pluralize'
import { useValidatedSearch } from '../../../useValidatedSearch'
import { BrainHomeSources } from '../../../features/knowledge/brainHomeSources'

interface TopicsSearch {
  q?: string
  status?: string
  flag?: string
  area?: string
}

const str = (value: unknown) => (typeof value === 'string' && value !== '' ? value : undefined)

export const Route = createFileRoute('/knowledge/subjects/$subject')({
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
  component: SubjectRoute,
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
  statusColumn((t: Topic) => topicMark(t), null),
  textColumn('items', 'Items', itemsLine, WIDTH.updated, HIDE_BELOW.updated),
]

const FACETS: Facet<Topic>[] = [
  { key: 'status', label: 'Status', values: (t) => [topicMark(t)?.label ?? 'Not reviewed'] },
  { key: 'flag', label: 'Attention', values: topicFlags },
]

function SubjectRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const { subject } = Route.useParams()
  const search = useValidatedSearch(Route)
  const [selection, setSelection] = useState<FacetSelection>(() => ({
    ...(search.status ? { status: [search.status] } : {}),
    ...(search.flag ? { flag: [search.flag] } : {}),
  }))
  const navigate = Route.useNavigate()
  const { topics, pending, failed, memoryRows } = useTopics(api, bootstrap)
  const inSubject = useMemo(
    () => topics.filter((t) => t.area && subjectSlug(t.area) === subject),
    [topics, subject],
  )
  const name = inSubject[0]?.area ?? subject
  const agreed = inSubject.filter((t) => t.state === 'agreed').length
  const rows = useMemo(
    () => [...inSubject].sort((a, b) => b.size - a.size || a.name.localeCompare(b.name)),
    [inSubject],
  )
  const missing = !pending && !failed && inSubject.length === 0
  return (
    <IndexPage
      header={{
        title: name,
        subtitle: pending
          ? 'Gathering topics'
          : `${pluralize(inSubject.length, 'topic')} · ${formatPercent(inSubject.length ? agreed / inSubject.length : 0)} agreed`,
        help: <KnowledgeHelp />,
      }}
      nav={knowledgeNav(api, bootstrap)}
      chrome="full"
      intro={
        pending || inSubject.length === 0 ? undefined : (
          <BrainHomeSources
            api={api}
            bootstrap={bootstrap}
            name={name}
            topics={inSubject}
            memory={memoryRows}
          />
        )
      }
      search={{
        label: `Search ${name} topics`,
        placeholder: `Search ${name} topics`,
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
      query={{
        data: pending ? undefined : rows,
        isPending: pending,
        isError: failed || missing,
        error: missing ? new ApiError('not found', 404) : null,
      }}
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

import { Badge } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useLocation, useRouter } from '@tanstack/react-router'
import { useMemo, useState, type ReactNode } from 'react'
import { unwrap } from '../../api/errors'
import type { ApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { AppLink, foldText } from '../../patterns'
import { useReviewItems } from './reviewItems'
import { decisionsAvailable } from './tabs'
import { topicHref, type TopicShape } from './topics'
import { TOPICS_KEY } from './useTopics'
import './KnowledgeNav.css'

const OPEN_KEY = 'knowledge-nav-open'
const TREE_LEAVES = 4

export const subjectSlug = (name: string) =>
  foldText(name)
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-|-$/g, '')

export const subjectHref = (name: string) => `/knowledge/subjects/${subjectSlug(name)}`

export interface Subject {
  name: string
  slug: string
  topics: TopicShape[]
}

export function subjectsOf(shapes: readonly TopicShape[]): Subject[] {
  const by = new Map<string, TopicShape[]>()
  for (const t of shapes) {
    if (!t.area) continue
    by.set(t.area, [...(by.get(t.area) ?? []), t])
  }
  return [...by.entries()]
    .map(([name, topics]) => ({
      name,
      slug: subjectSlug(name),
      topics: [...topics].sort((a, b) => sizeOf(b) - sizeOf(a) || a.name.localeCompare(b.name)),
    }))
    .sort((a, b) => b.topics.length - a.topics.length || a.name.localeCompare(b.name))
}

const sizeOf = (t: TopicShape) =>
  t.definitions.length + t.decisions.length + t.memory.length + t.answers.length

export function useTopicShapes(api: ApiClient, bootstrap: Pick<Bootstrap, 'switches'>) {
  return useQuery({
    queryKey: TOPICS_KEY,
    queryFn: () =>
      unwrap(api.GET('/api/knowledge/topics')).then((body) => body.topics as TopicShape[]),
    enabled: bootstrap.switches?.knowledge === true,
    staleTime: 60_000,
  })
}

function readOpen(): Set<string> {
  try {
    const raw = JSON.parse(localStorage.getItem(OPEN_KEY) ?? '[]') as unknown
    return new Set(Array.isArray(raw) ? raw.filter((v): v is string => typeof v === 'string') : [])
  } catch {
    return new Set()
  }
}

function writeOpen(open: ReadonlySet<string>) {
  try {
    localStorage.setItem(OPEN_KEY, JSON.stringify([...open]))
  } catch {
    return
  }
}

interface Place {
  id: string
  label: string
  href: string
  count?: number
  match: (path: string, search: string) => boolean
}

export function KnowledgeNav({
  api,
  bootstrap,
}: {
  api: ApiClient
  bootstrap: Pick<Bootstrap, 'switches'>
}) {
  const { pathname, searchStr } = useLocation()
  const router = useRouter()
  const shapes = useTopicShapes(api, bootstrap)
  const review = useReviewItems()
  const [open, setOpen] = useState<Set<string>>(readOpen)
  const [q, setQ] = useState('')
  const [narrowOpen, setNarrowOpen] = useState(false)
  const subjects = useMemo(() => subjectsOf(shapes.data ?? []), [shapes.data])
  const needsCount = review.pending ? 0 : review.items.length
  const search = searchStr ?? ''
  const kindIs = (kind: string) => new URLSearchParams(search).get('kind') === kind

  const places: Place[] = [
    { id: 'home', label: 'Home', href: '/knowledge', match: (p) => p === '/knowledge' },
    {
      id: 'review',
      label: 'Needs review',
      href: '/knowledge/review',
      count: needsCount,
      match: (p) => p.startsWith('/knowledge/review'),
    },
    {
      id: 'all',
      label: 'Browse everything',
      href: '/knowledge/all',
      match: (p) => p.startsWith('/knowledge/all'),
    },
    {
      id: 'map',
      label: 'Map',
      href: '/knowledge/map',
      match: (p) => p.startsWith('/knowledge/map'),
    },
  ]
  const types: Place[] = [
    {
      id: 'definitions',
      label: 'Definitions',
      href: '/knowledge/definitions',
      match: (p) =>
        p.startsWith('/knowledge/definitions') && !kindIs('Ready answer') && !kindIs('Model'),
    },
    ...(decisionsAvailable(bootstrap)
      ? [
          {
            id: 'decisions',
            label: 'Decisions',
            href: '/knowledge/decisions',
            match: (p: string) =>
              p.startsWith('/knowledge/decisions') || p.startsWith('/decisions'),
          },
        ]
      : []),
    {
      id: 'memory',
      label: 'Learned',
      href: '/knowledge/memory',
      match: (p) => p.startsWith('/knowledge/memory'),
    },
    {
      id: 'answers',
      label: 'Ready answers',
      href: '/knowledge/definitions?kind=Ready%20answer',
      match: (p) => p.startsWith('/knowledge/definitions') && kindIs('Ready answer'),
    },
    {
      id: 'models',
      label: 'Semantic models',
      href: '/knowledge/definitions?kind=Model',
      match: (p) =>
        (p.startsWith('/knowledge/definitions') && kindIs('Model')) ||
        p.startsWith('/semantic-layer'),
    },
  ]
  const sources: Place[] = [
    {
      id: 'data',
      label: 'Data',
      href: '/library?view=data',
      match: (p, s) => p === '/library' && !s.includes('view=files') && !s.includes('map=open'),
    },
    {
      id: 'documents',
      label: 'Documents',
      href: '/library?view=files',
      match: (p, s) => p.startsWith('/library') && s.includes('view=files'),
    },
    {
      id: 'people',
      label: 'People and projects',
      href: '/library?map=open',
      match: (p, s) => p === '/library' && s.includes('map=open'),
    },
  ]

  const term = foldText(q.trim())
  const currentSubject = subjects.find(
    (s) => pathname === subjectHref(s.name) || s.topics.some((t) => pathname === topicHref(t.id)),
  )?.name
  const shown = term
    ? subjects
        .map((s) => ({
          ...s,
          hits: s.topics.filter((t) => foldText(t.name).includes(term)),
          self: foldText(s.name).includes(term),
        }))
        .filter((s) => s.self || s.hits.length > 0)
    : subjects.map((s) => ({ ...s, hits: s.topics, self: false }))
  const toggle = (name: string) => {
    const next = new Set(open)
    if (next.has(name)) next.delete(name)
    else next.add(name)
    setOpen(next)
    writeOpen(next)
  }

  const item = (p: Place) => (
    <AppLink
      key={p.id}
      className="sidenav__item"
      href={p.href}
      aria-current={p.match(pathname, search) ? 'page' : undefined}
    >
      <span>{p.label}</span>
      {p.count ? (
        <Badge variant="pill" color="amber-inverse">
          {p.count}
          <span className="tw:sr-only"> waiting on you</span>
        </Badge>
      ) : null}
    </AppLink>
  )

  const tree: ReactNode = (
    <div className="knav-tree">
      {shapes.isPending ? (
        <p className="knav-calm">Loading subjects</p>
      ) : shown.length === 0 ? (
        <p className="knav-calm">{term ? 'No subject or topic matches.' : 'No subjects yet.'}</p>
      ) : (
        shown.map((s) => {
          const expanded = term ? true : open.has(s.name) || currentSubject === s.name
          const leaves = term ? s.hits.slice(0, 5) : s.topics.slice(0, TREE_LEAVES)
          const href = subjectHref(s.name)
          return (
            <div key={s.slug}>
              <div className="knav-branch" data-on={pathname === href ? '' : undefined}>
                {term ? (
                  <span className="knav-caret" aria-hidden="true">
                    <span data-open="">›</span>
                  </span>
                ) : (
                  <button
                    type="button"
                    className="knav-caret"
                    aria-label={`${expanded ? 'Collapse' : 'Expand'} ${s.name}`}
                    aria-expanded={expanded}
                    onClick={() => toggle(s.name)}
                  >
                    <span aria-hidden="true" data-open={expanded ? '' : undefined}>
                      ›
                    </span>
                  </button>
                )}
                <AppLink className="knav-branch__link" href={href}>
                  <span className="knav-branch__name">{s.name}</span>
                  <span className="knav-count">{term ? s.hits.length : s.topics.length}</span>
                </AppLink>
              </div>
              {expanded ? (
                <div className="knav-leaves">
                  {leaves.map((t) => (
                    <AppLink
                      key={t.id}
                      className="knav-leaf"
                      href={topicHref(t.id)}
                      aria-current={pathname === topicHref(t.id) ? 'page' : undefined}
                    >
                      {t.name}
                    </AppLink>
                  ))}
                  {(term ? s.hits.length : s.topics.length) > leaves.length ? (
                    <AppLink
                      className="knav-leaf knav-leaf--more"
                      href={term ? `${href}?q=${encodeURIComponent(q.trim())}` : href}
                    >
                      {term ? `All ${s.hits.length} matches` : `All ${s.topics.length} topics`}
                    </AppLink>
                  ) : null}
                </div>
              ) : null}
            </div>
          )
        })
      )}
    </div>
  )

  const body = (
    <>
      <label className="knav-search">
        <span aria-hidden="true">⌕</span>
        <input
          value={q}
          onChange={(e) => setQ(e.target.value)}
          onKeyDown={(e) => {
            if (e.key !== 'Enter') return
            const first = shown[0]
            const hit = first?.hits[0]
            if (hit) void router.navigate({ href: topicHref(hit.id) })
            else if (first) void router.navigate({ href: subjectHref(first.name) })
          }}
          placeholder="Jump to a subject or topic"
          aria-label="Jump to a subject or topic"
        />
      </label>
      <div className="knav-group">{places.map(item)}</div>
      <p className="sidenav__title">By type</p>
      <div className="knav-group">{types.map(item)}</div>
      <p className="sidenav__title">
        Subjects{subjects.length ? <span className="knav-count"> {subjects.length}</span> : null}
      </p>
      {tree}
      <p className="sidenav__title">Sources</p>
      <div className="knav-group">{sources.map(item)}</div>
    </>
  )

  return (
    <nav className="knav" aria-label="Knowledge">
      <button
        type="button"
        className="knav-toggle"
        aria-expanded={narrowOpen}
        onClick={() => setNarrowOpen((v) => !v)}
      >
        Browse Knowledge
        <span aria-hidden="true" data-open={narrowOpen ? '' : undefined}>
          ›
        </span>
      </button>
      <div className="knav-body" data-open={narrowOpen ? '' : undefined}>
        <p className="sidenav__title knav-title">Knowledge</p>
        {body}
      </div>
    </nav>
  )
}

export function knowledgeNav(api: ApiClient, bootstrap: Pick<Bootstrap, 'switches'>): ReactNode {
  return bootstrap.switches?.knowledge === true ? (
    <KnowledgeNav api={api} bootstrap={bootstrap} />
  ) : undefined
}

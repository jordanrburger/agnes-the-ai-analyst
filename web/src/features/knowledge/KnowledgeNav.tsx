import { Badge } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useLocation, useRouter } from '@tanstack/react-router'
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { unwrap } from '../../api/errors'
import type { ApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { UiIcon } from '../../chrome/railIcons'
import { AppLink, foldText } from '../../patterns'
import { AgnesIcon, type AgnesIconName } from '../../patterns/icons/AgnesIcon'
import { useReviewItems } from './reviewItems'
import { decisionsAvailable } from './tabs'
import { topicHref, type TopicShape } from './topics'
import { TOPICS_KEY, useTopics } from './useTopics'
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

type PlaceIcon = { agnes: AgnesIconName } | { ui: string }

interface Place {
  id: string
  label: string
  href: string
  icon: PlaceIcon
  count?: number
  match: (path: string, search: string) => boolean
}

const placeIcon = (icon: PlaceIcon) =>
  'agnes' in icon ? (
    <AgnesIcon name={icon.agnes} size={16} className="knav-ico" />
  ) : (
    <UiIcon name={icon.ui} size={16} className="knav-ico" />
  )

export function KnowledgeNav({
  api,
  bootstrap,
}: {
  api: ApiClient
  bootstrap: Pick<Bootstrap, 'switches' | 'user'>
}) {
  const { pathname, searchStr } = useLocation()
  const router = useRouter()
  const shapes = useTopicShapes(api, bootstrap)
  const review = useReviewItems()
  const full = useTopics(api, bootstrap, true)
  const aliases = useMemo(
    () => new Map(full.topics.map((t) => [t.id, t.aliases.map(foldText)])),
    [full.topics],
  )
  const [open, setOpen] = useState<Set<string>>(readOpen)
  const [q, setQ] = useState('')
  const [narrowOpen, setNarrowOpen] = useState(false)
  const navRef = useRef<HTMLElement>(null)
  const subjects = useMemo(() => subjectsOf(shapes.data ?? []), [shapes.data])
  const needsCount = review.pending ? 0 : review.items.length
  const search = searchStr ?? ''
  const kindIs = (kind: string) => new URLSearchParams(search).get('kind') === kind

  const places: Place[] = [
    {
      id: 'home',
      label: 'Home',
      icon: { agnes: 'home' },
      href: '/knowledge',
      match: (p) => p === '/knowledge',
    },
    {
      id: 'review',
      label: 'Needs review',
      icon: { ui: 'checklist' },
      href: '/knowledge/review',
      count: needsCount,
      match: (p) => p.startsWith('/knowledge/review'),
    },
    {
      id: 'map',
      label: 'Map',
      icon: { ui: 'compass' },
      href: '/knowledge/map',
      match: (p) => p.startsWith('/knowledge/map'),
    },
  ]
  const types: Place[] = [
    {
      id: 'topics',
      label: 'Topics',
      icon: { agnes: 'collection' },
      href: '/knowledge/topics',
      match: (p) => p === '/knowledge/topics',
    },
    {
      id: 'all',
      label: 'All knowledge',
      icon: { agnes: 'library' },
      href: '/knowledge/all',
      match: (p) => p.startsWith('/knowledge/all'),
    },
    {
      id: 'definitions',
      label: 'Definitions',
      icon: { agnes: 'metrics' },
      href: '/knowledge/definitions',
      match: (p) =>
        p.startsWith('/knowledge/definitions') && !kindIs('Ready answer') && !kindIs('Model'),
    },
    ...(decisionsAvailable(bootstrap)
      ? [
          {
            id: 'decisions',
            label: 'Decisions',
            icon: { ui: 'flag' } as PlaceIcon,
            href: '/knowledge/decisions',
            match: (p: string) =>
              p.startsWith('/knowledge/decisions') || p.startsWith('/decisions'),
          },
        ]
      : []),
    {
      id: 'memory',
      label: 'Learned',
      icon: { agnes: 'memory' },
      href: '/knowledge/memory',
      match: (p) => p.startsWith('/knowledge/memory'),
    },
    {
      id: 'answers',
      label: 'Ready answers',
      icon: { agnes: 'certified' },
      href: '/knowledge/definitions?kind=Ready%20answer',
      match: (p) => p.startsWith('/knowledge/definitions') && kindIs('Ready answer'),
    },
    {
      id: 'models',
      label: 'Semantic models',
      icon: { agnes: 'table' },
      href: '/knowledge/definitions?kind=Model',
      match: (p) =>
        (p.startsWith('/knowledge/definitions') && kindIs('Model')) ||
        p.startsWith('/semantic-layer'),
    },
  ]
  const sources: Place[] = [
    {
      id: 'data',
      label: 'Data packages',
      icon: { agnes: 'data' },
      href: '/library?view=data',
      match: (p, s) => p === '/library' && !s.includes('view=files') && !s.includes('map=open'),
    },
    {
      id: 'documents',
      label: 'Documents',
      icon: { agnes: 'file' },
      href: '/library?view=files',
      match: (p, s) => p.startsWith('/library') && s.includes('view=files'),
    },
    {
      id: 'people',
      label: 'People and projects',
      icon: { agnes: 'group' },
      href: '/library?map=open',
      match: (p, s) => p === '/library' && s.includes('map=open'),
    },
  ]

  const term = foldText(q.trim())
  const currentTopic = subjects
    .flatMap((s) => s.topics.map((t) => ({ subject: s.name, topic: t })))
    .find((x) => pathname === topicHref(x.topic.id))
  const currentSubject =
    subjects.find((s) => pathname === subjectHref(s.name))?.name ?? currentTopic?.subject
  const shown = term
    ? subjects
        .map((s) => ({
          ...s,
          hits: s.topics.filter(
            (t) =>
              foldText(t.name).includes(term) ||
              (aliases.get(t.id) ?? []).some((a) => a.includes(term)),
          ),
          self: foldText(s.name).includes(term),
        }))
        .filter((s) => s.self || s.hits.length > 0)
    : subjects.map((s) => ({ ...s, hits: s.topics, self: false }))
  const toggle = (name: string) => {
    const next = new Set<string>(open.has(name) ? [] : [name])
    setOpen(next)
    writeOpen(next)
  }
  const here =
    [...places, ...types, ...sources].find((p) => p.match(pathname, search))?.label ??
    currentSubject ??
    'Knowledge'

  useEffect(() => {
    setNarrowOpen(false)
  }, [pathname, search])

  useEffect(() => {
    const scroller = navRef.current?.closest('.sidenav-page__nav')
    const on = navRef.current?.querySelector<HTMLElement>('[aria-current="page"], [data-on]')
    if (!scroller || !on) return
    const box = scroller.getBoundingClientRect()
    const at = on.getBoundingClientRect()
    if (at.top < box.top || at.bottom > box.bottom)
      scroller.scrollTop += at.top - box.top - box.height / 3
  }, [pathname, search, subjects.length])

  const item = (p: Place) => (
    <AppLink
      key={p.id}
      className="sidenav__item knav-item"
      href={p.href}
      aria-current={p.match(pathname, search) ? 'page' : undefined}
    >
      {placeIcon(p.icon)}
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
        <p className="knav-calm">{term ? 'Nothing matches.' : 'No subjects yet.'}</p>
      ) : (
        shown.map((s) => {
          const expanded = term ? true : open.has(s.name) || currentSubject === s.name
          const leaves = term ? s.hits.slice(0, 5) : s.topics.slice(0, TREE_LEAVES)
          const href = subjectHref(s.name)
          const total = term ? s.hits.length : s.topics.length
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
                <AppLink
                  className="knav-branch__link"
                  href={href}
                  aria-current={pathname === href ? 'page' : undefined}
                >
                  <span className="knav-branch__name">{s.name}</span>
                  <span className="knav-count">{total}</span>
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
                  {currentTopic &&
                  currentSubject === s.name &&
                  !term &&
                  !leaves.some((t) => t.id === currentTopic.topic.id) ? (
                    <AppLink className="knav-leaf" href={pathname} aria-current="page">
                      {currentTopic.topic.name}
                    </AppLink>
                  ) : null}
                  {total > leaves.length ? (
                    <AppLink
                      className="knav-leaf knav-leaf--more"
                      href={term ? `${href}?q=${encodeURIComponent(q.trim())}` : href}
                    >
                      {term ? `All ${total} matches` : `All ${total} topics`}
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

  return (
    <nav className="knav" aria-label="Knowledge" ref={navRef}>
      <button
        type="button"
        className="knav-toggle"
        aria-expanded={narrowOpen}
        onClick={() => setNarrowOpen((v) => !v)}
      >
        <span className="knav-toggle__here">
          <span className="knav-toggle__label">Knowledge</span>
          {here !== 'Knowledge' ? <span>{here}</span> : null}
        </span>
        <span
          aria-hidden="true"
          className="knav-toggle__caret"
          data-open={narrowOpen ? '' : undefined}
        >
          ›
        </span>
      </button>
      <div className="knav-body" data-open={narrowOpen ? '' : undefined}>
        <div className="knav-group">{places.map(item)}</div>
        <p className="sidenav__title">Browse</p>
        <div className="knav-group">{types.map(item)}</div>
        <p className="sidenav__title knav-subjects-title">
          Subjects
          {term ? (
            <span className="knav-count">
              {shown.reduce((n, x) => n + x.hits.length, 0)} topics match
            </span>
          ) : subjects.length ? (
            <span className="knav-count">{subjects.length}</span>
          ) : null}
        </p>
        {subjects.length > 6 || term ? (
          <label className="knav-search">
            <span className="tw:sr-only">Filter subjects and topics</span>
            <input
              type="search"
              value={q}
              onChange={(e) => setQ(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Escape') setQ('')
                if (e.key !== 'Enter') return
                const first = shown[0]
                const hit = first?.hits[0]
                if (hit) void router.navigate({ href: topicHref(hit.id) })
                else if (first) void router.navigate({ href: subjectHref(first.name) })
              }}
              placeholder="Filter subjects and topics"
            />
          </label>
        ) : null}
        {tree}
        <p className="sidenav__title">Sources</p>
        <div className="knav-group">{sources.map(item)}</div>
      </div>
    </nav>
  )
}

export function knowledgeNav(
  api: ApiClient,
  bootstrap: Pick<Bootstrap, 'switches' | 'user'>,
): ReactNode {
  return bootstrap.switches?.knowledge === true ? (
    <KnowledgeNav api={api} bootstrap={bootstrap} />
  ) : undefined
}

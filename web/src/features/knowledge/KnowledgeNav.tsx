import { Badge, ButtonInline, Skeleton } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useLocation } from '@tanstack/react-router'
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
import { TOPICS_KEY } from './useTopics'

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
  const shapes = useTopicShapes(api, bootstrap)
  const review = useReviewItems()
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
  const browse: Place[] = [
    {
      id: 'topics',
      label: 'Topics',
      icon: { agnes: 'collection' },
      href: '/knowledge/topics',
      match: (p) => p === '/knowledge/topics' || p.startsWith('/knowledge/all'),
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
    {
      id: 'data',
      label: 'Data packages',
      icon: { agnes: 'data' },
      href: '/library?view=data',
      match: (p, s) => p === '/library' && !s.includes('view=files'),
    },
    {
      id: 'documents',
      label: 'Documents',
      icon: { agnes: 'file' },
      href: '/library?view=files',
      match: (p, s) => p.startsWith('/library') && s.includes('view=files'),
    },
  ]

  const currentSubject = subjects.find(
    (s) => pathname === subjectHref(s.name) || s.topics.some((t) => pathname === topicHref(t.id)),
  )?.name
  const here =
    [...places, ...browse].find((p) => p.match(pathname, search))?.label ??
    currentSubject ??
    'Knowledge'

  useEffect(() => {
    setNarrowOpen(false)
  }, [pathname, search])

  useEffect(() => {
    const scroller = navRef.current?.closest('.sidenav-page__nav')
    const on = navRef.current?.querySelector<HTMLElement>('[aria-current="page"]')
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

  return (
    <nav className="knav" aria-label="Knowledge" ref={navRef}>
      <ButtonInline
        variant="custom"
        color="custom"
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
      </ButtonInline>
      <div className="knav-body" data-open={narrowOpen ? '' : undefined}>
        <div className="knav-group">{places.map(item)}</div>
        <p className="sidenav__title">Browse</p>
        <div className="knav-group">{browse.map(item)}</div>
        <p className="sidenav__title">Subjects</p>
        <div className="knav-group">
          {shapes.isPending ? (
            [0, 1, 2].map((n) => (
              <div className="sidenav__item" key={n} aria-hidden="true">
                <Skeleton height="xxs" />
              </div>
            ))
          ) : subjects.length === 0 ? (
            <p className="knav-calm">No subjects yet.</p>
          ) : (
            subjects.map((s) => {
              const href = subjectHref(s.name)
              const on = currentSubject === s.name
              return (
                <AppLink
                  key={s.slug}
                  className="sidenav__item knav-subject"
                  href={href}
                  aria-current={pathname === href ? 'page' : undefined}
                  data-within={on && pathname !== href ? '' : undefined}
                >
                  <span>{s.name}</span>
                  <span className="knav-count">{s.topics.length}</span>
                </AppLink>
              )
            })
          )}
        </div>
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

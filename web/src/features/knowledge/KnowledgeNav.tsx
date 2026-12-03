import { Badge, ButtonInline } from '@keboola/design'
import { useQuery } from '@tanstack/react-query'
import { useLocation } from '@tanstack/react-router'
import { useEffect, useMemo, useRef, useState, type ReactNode, type RefObject } from 'react'
import { unwrap } from '../../api/errors'
import type { ApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { brandNames } from '../../brand'
import { UiIcon } from '../../chrome/railIcons'
import { AppLink, DeltaChip, StateView, StatusMark, foldText, formatNumber } from '../../patterns'
import { brainScoreAvailable, useBrainScoreSummary } from '../brain-score/api'
import { AgnesIcon, type AgnesIconName } from '../../patterns/icons/AgnesIcon'
import { brainHomeOn } from './brainHomeSwitch'
import { menuPages, ownerOf, type BrainBootstrap, type BrainPage } from './brainPages'
import { definitionKind } from './definitionGroups'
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
  meta?: ReactNode
  attention?: { tone: 'failed' | 'needs-you'; label: string }
  hint?: string
  match: (path: string, search: string) => boolean
}

const BRAIN_PAGES_PLACE: Place = {
  id: 'brain-pages',
  label: 'Brain pages',
  icon: { agnes: 'artifacts' },
  href: '/artifacts?origin=brain',
  match: (p, s) => p === '/artifacts' && new URLSearchParams(s).get('origin') === 'brain',
}

const placeIcon = (icon: PlaceIcon) =>
  'agnes' in icon ? (
    <AgnesIcon name={icon.agnes} size={16} className="knav-ico" />
  ) : (
    <UiIcon name={icon.ui} size={16} className="knav-ico" />
  )

type ScoreSummary = ReturnType<typeof useBrainScoreSummary>['data']

function scorePlace(summary: ScoreSummary): Place {
  const score = summary?.score ?? null
  const change = summary?.change ?? 0
  const leaks = summary?.needs_attention.leaks ?? 0
  const drifts = summary?.needs_attention.open_drifts ?? 0
  const attention: Place['attention'] =
    leaks > 0
      ? { tone: 'failed', label: 'Leak' }
      : drifts > 0
        ? { tone: 'needs-you', label: 'Answer changed' }
        : undefined
  const moved =
    change === 0 ? '' : `, ${change > 0 ? 'up' : 'down'} ${formatNumber(Math.abs(change))}`
  const hint =
    summary && score !== null ? `${summary.title}: ${formatNumber(score)}${moved}` : undefined
  return {
    id: 'score',
    label: 'Brain Score',
    icon: { ui: 'activity' },
    href: '/knowledge/score',
    meta:
      score === null ? undefined : (
        <>
          {formatNumber(score)}
          {change !== 0 ? (
            <DeltaChip
              movement={change > 0 ? 'up' : 'down'}
              tone={change > 0 ? 'good' : 'bad'}
              short={formatNumber(Math.abs(change))}
              text={`${change > 0 ? 'Up' : 'Down'} ${formatNumber(Math.abs(change))} since the last run`}
            />
          ) : null}
        </>
      ),
    attention,
    hint,
    match: (p) => p.startsWith('/knowledge/score'),
  }
}

function useNarrowNav(pathname: string, search: string, settle: number) {
  const [narrowOpen, setNarrowOpen] = useState(false)
  const navRef = useRef<HTMLElement>(null)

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
  }, [pathname, search, settle])

  return { narrowOpen, setNarrowOpen, navRef }
}

function placeItem(p: Place, pathname: string, search: string) {
  return (
    <AppLink
      key={p.id}
      className="sidenav__item knav-item"
      href={p.href}
      aria-current={p.match(pathname, search) ? 'page' : undefined}
      title={p.hint}
      aria-label={
        p.hint ? [p.label, p.hint, p.attention?.label].filter(Boolean).join(', ') : undefined
      }
    >
      {placeIcon(p.icon)}
      <span>{p.label}</span>
      {p.meta ? <span className="knav-count">{p.meta}</span> : null}
      {p.attention ? (
        <StatusMark compact tone={p.attention.tone} label={p.attention.label} />
      ) : null}
      {p.count ? (
        <Badge variant="pill" color="amber-inverse">
          {p.count}
          <span className="tw:sr-only"> waiting on you</span>
        </Badge>
      ) : null}
    </AppLink>
  )
}

function NavFrame({
  here,
  narrowOpen,
  setNarrowOpen,
  navRef,
  children,
}: {
  here: string
  narrowOpen: boolean
  setNarrowOpen: (next: (open: boolean) => boolean) => void
  navRef: RefObject<HTMLElement | null>
  children: ReactNode
}) {
  return (
    <nav className="knav" aria-label="Brain" ref={navRef}>
      <ButtonInline
        variant="custom"
        color="custom"
        className="knav-toggle"
        aria-expanded={narrowOpen}
        onClick={() => setNarrowOpen((v) => !v)}
      >
        <span className="knav-toggle__here">
          <span className="knav-toggle__label">Brain</span>
          {here !== 'Brain' ? <span>{here}</span> : null}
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
        {children}
      </div>
    </nav>
  )
}

function DomainLinks({
  pending,
  subjects,
  currentSubject,
  pathname,
  counts,
}: {
  pending: boolean
  subjects: Subject[]
  currentSubject: string | undefined
  pathname: string
  counts: boolean
}) {
  return (
    <div className="knav-group">
      {pending ? (
        <StateView state="loading" size="inline" message="Loading domains" />
      ) : subjects.length === 0 ? (
        <p className="knav-calm">No domains yet.</p>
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
              {counts ? <span className="knav-count">{s.topics.length}</span> : null}
            </AppLink>
          )
        })
      )}
    </div>
  )
}

const subjectOf = (subjects: Subject[], pathname: string) =>
  subjects.find(
    (s) => pathname === subjectHref(s.name) || s.topics.some((t) => pathname === topicHref(t.id)),
  )?.name

export function KnowledgeNav({
  api,
  bootstrap,
}: {
  api: ApiClient
  bootstrap: Pick<Bootstrap, 'switches' | 'user' | 'nav'>
}) {
  const { pathname, searchStr } = useLocation()
  const shapes = useTopicShapes(api, bootstrap)
  const review = useReviewItems()
  const subjects = useMemo(() => subjectsOf(shapes.data ?? []), [shapes.data])
  const needsCount = review.pending ? 0 : review.items.length
  const scoreOn = brainScoreAvailable(bootstrap)
  const summary = useBrainScoreSummary(api, bootstrap).data
  const search = searchStr ?? ''
  const { narrowOpen, setNarrowOpen, navRef } = useNarrowNav(pathname, search, subjects.length)
  const kindIs = (kind: string) =>
    definitionKind(new URLSearchParams(search).get('kind') ?? '') === kind

  const places: Place[] = [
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
    ...(scoreOn ? [scorePlace(summary)] : []),
  ]
  const browse: Place[] = [
    {
      id: 'topics',
      label: 'Topics',
      icon: { agnes: 'collection' },
      href: '/knowledge/topics',
      match: (p) => p === '/knowledge/topics',
    },
    {
      id: 'definitions',
      label: 'Semantic layer',
      icon: { agnes: 'metrics' },
      href: '/knowledge/definitions',
      match: (p) =>
        (p.startsWith('/knowledge/definitions') && !kindIs('Certified query')) ||
        p.startsWith('/semantic-layer'),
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
      label: 'Company memory',
      icon: { agnes: 'memory' },
      href: '/knowledge/memory',
      match: (p) => p.startsWith('/knowledge/memory'),
    },
    ...(bootstrap.nav?.can.brain_pages === true ? [BRAIN_PAGES_PLACE] : []),
    {
      id: 'answers',
      label: 'Certified queries',
      icon: { agnes: 'certified' },
      href: '/knowledge/definitions?kind=Certified%20query',
      match: (p) => p.startsWith('/knowledge/definitions') && kindIs('Certified query'),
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

  const currentSubject = subjectOf(subjects, pathname)
  const here =
    [...places, ...browse].find((p) => p.match(pathname, search))?.label ??
    currentSubject ??
    'Brain'

  return (
    <NavFrame here={here} narrowOpen={narrowOpen} setNarrowOpen={setNarrowOpen} navRef={navRef}>
      <div className="knav-group">{places.map((p) => placeItem(p, pathname, search))}</div>
      <p className="sidenav__title">Browse</p>
      <div className="knav-group">{browse.map((p) => placeItem(p, pathname, search))}</div>
      <p className="sidenav__title">Domains</p>
      <DomainLinks
        pending={shapes.isPending}
        subjects={subjects}
        currentSubject={currentSubject}
        pathname={pathname}
        counts
      />
    </NavFrame>
  )
}

const BRAIN_ICONS: Record<string, PlaceIcon> = {
  home: { agnes: 'home' },
  map: { ui: 'compass' },
  review: { ui: 'checklist' },
  learned: { ui: 'sparkle' },
  'my-memory': { ui: 'user' },
  'company-memory': { agnes: 'memory' },
  'semantic-layer': { agnes: 'metrics' },
}

function BrainNav({ api, bootstrap }: { api: ApiClient; bootstrap: BrainBootstrap }) {
  const { pathname, searchStr } = useLocation()
  const shapes = useTopicShapes(api, bootstrap)
  const review = useReviewItems()
  const subjects = useMemo(() => subjectsOf(shapes.data ?? []), [shapes.data])
  const summary = useBrainScoreSummary(api, bootstrap).data
  const search = searchStr ?? ''
  const { narrowOpen, setNarrowOpen, navRef } = useNarrowNav(pathname, search, subjects.length)
  const owner = ownerOf(pathname)

  const place = (page: BrainPage): Place => {
    const match = (p: string) => ownerOf(p)?.id === page.id
    if (page.id === 'score') return { ...scorePlace(summary), match }
    return {
      id: page.id,
      label: page.label,
      href: page.href,
      icon: BRAIN_ICONS[page.id] ?? { agnes: 'memory' },
      count: page.id === 'review' && !review.pending ? review.items.length : undefined,
      match,
    }
  }
  const main = menuPages('main', bootstrap).map(place)
  const stores = menuPages('stores', bootstrap).flatMap((page) =>
    page.id === 'company-memory' && bootstrap.nav?.can.brain_pages === true
      ? [place(page), BRAIN_PAGES_PLACE]
      : [place(page)],
  )
  const domainsOn = menuPages('domains', bootstrap).length > 0
  const currentSubject = subjectOf(subjects, pathname)
  const here =
    [...main, ...stores].find((p) => p.match(pathname, search))?.label ??
    currentSubject ??
    (owner && !owner.hidden ? owner.label : 'Brain')

  return (
    <NavFrame here={here} narrowOpen={narrowOpen} setNarrowOpen={setNarrowOpen} navRef={navRef}>
      <div className="knav-group">{main.map((p) => placeItem(p, pathname, search))}</div>
      <p className="sidenav__title">{`What ${brandNames(bootstrap.instance).short} knows`}</p>
      <div className="knav-group">{stores.map((p) => placeItem(p, pathname, search))}</div>
      {domainsOn ? (
        <>
          <p className="sidenav__title">Your domains</p>
          <DomainLinks
            pending={shapes.isPending}
            subjects={subjects}
            currentSubject={currentSubject}
            pathname={pathname}
            counts={false}
          />
        </>
      ) : null}
    </NavFrame>
  )
}

export function knowledgeNav(api: ApiClient, bootstrap: BrainBootstrap): ReactNode {
  if (bootstrap.switches?.knowledge !== true) return undefined
  return brainHomeOn(bootstrap) ? (
    <BrainNav api={api} bootstrap={bootstrap} />
  ) : (
    <KnowledgeNav api={api} bootstrap={bootstrap} />
  )
}

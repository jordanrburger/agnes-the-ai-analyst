import { useQuery } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import { useMemo, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { brandNames } from '../../brand'
import {
  AppLink,
  DebouncedSearchInput,
  IndexBody,
  IndexCardLink,
  KpiTiles,
  ListRow,
  LoadFailed,
  StateView,
  StatusMark,
  formatNumber,
  formatPercent,
  pluralize,
  type DetailPageProps,
  type DetailSection,
  type IndexGroup,
  type KpiTile,
} from '../../patterns'
import { sessionAnalysisApi } from '../admin-session-analysis/api'
import { brainScoreAvailable, useBrainScoreSummary } from '../brain-score/api'
import { improvementApi } from '../improvement/api'
import {
  brainMap,
  subPagesOf,
  type BrainBootstrap,
  type BrainSubPage,
  type MapPart,
} from './brainPages'
import { subjectHref, subjectsOf, useTopicShapes, type Subject } from './KnowledgeNav'
import { useReviewItems, type ReviewItem } from './reviewItems'
import type { TopicShape } from './topics'

const WAITING_SHOWN = 3

const MARK: Record<ReviewItem['mark'], { tone: 'failed' | 'needs-you'; label: string }> = {
  conflict: { tone: 'failed', label: 'Conflict' },
  settled: { tone: 'needs-you', label: 'Out of date' },
  you: { tone: 'needs-you', label: 'Waiting on you' },
  question: { tone: 'needs-you', label: 'Open question' },
}

interface MapCard {
  key: string
  href: string
  title: string
  description: string
  detail?: ReactNode
  subPages: BrainSubPage[]
}

function domainsLine(subjects: Subject[]): string {
  const shown = subjects.slice(0, 4).map((s) => s.name)
  const rest = subjects.length - shown.length
  return rest > 0 ? `${shown.join(' · ')} and ${formatNumber(rest)} more` : shown.join(' · ')
}

function mapCards(
  column: MapPart,
  bootstrap: BrainBootstrap,
  subjects: Subject[],
  waiting: number,
): MapCard[] {
  return column.pages.flatMap((page): MapCard[] => {
    if (page.id === 'domains') {
      const first = subjects[0]
      if (!first) return []
      return [
        {
          key: page.id,
          href: subjectHref(first.name),
          title: page.label,
          description: page.description,
          detail: domainsLine(subjects),
          subPages: [],
        },
      ]
    }
    const needsYou = page.id === 'review' && waiting > 0
    return [
      {
        key: page.id,
        href: page.href,
        title: page.label,
        description: page.description,
        detail: needsYou ? <StatusMark tone="needs-you" label="Needs you" /> : undefined,
        subPages: subPagesOf(page, bootstrap).filter((sub) => sub.href !== page.href),
      },
    ]
  })
}

export function BrainPartsMap({
  label,
  bootstrap,
  admin,
  subjects,
  waiting,
}: {
  label: string
  bootstrap: BrainBootstrap
  admin: boolean
  subjects: Subject[]
  waiting: number
}) {
  const navigate = useNavigate()
  const groups: IndexGroup<MapCard>[] = brainMap(bootstrap, admin)
    .map((column) => ({
      key: column.part.id,
      label: column.title,
      countLabel: column.step,
      rows: mapCards(column, bootstrap, subjects, waiting),
    }))
    .filter((group) => group.rows.length > 0)
  const open = (href: string) => void navigate({ href })
  return (
    <IndexBody<MapCard>
      view="cards"
      columns={[]}
      rows={groups.flatMap((group) => group.rows)}
      groups={groups}
      rowKey={(card) => card.key}
      state="ready"
      messages={{ loading: `Loading ${label}`, empty: 'No Brain parts are on for you yet.' }}
      onRowActivate={(card) => open(card.href)}
      rowActions={{
        menu: (card) => card.subPages.map((sub) => ({ label: sub.label, href: sub.href })),
        label: (card) => `Pages in ${card.title}`,
      }}
      card={(card) => (
        <IndexCardLink
          href={card.href}
          title={card.title}
          description={card.description}
          detail={card.detail}
          onActivate={() => open(card.href)}
        />
      )}
    />
  )
}

function searchExamples(subjects: Subject[]): string[] {
  const names = [
    ...subjects.slice(0, 1).map((s) => s.name),
    ...subjects.flatMap((s) => s.topics.slice(0, 1).map((t) => t.name)),
  ]
  return [...new Set(names)].slice(0, 3)
}

const allKnowledgeHref = (q: string) => `/knowledge/all?q=${encodeURIComponent(q)}`

function BrainSearch({ brand }: { brand: string }) {
  const navigate = useNavigate()
  return (
    <DebouncedSearchInput
      q={undefined}
      label={`Ask what ${brand} knows`}
      placeholder={`Search what ${brand} knows: a term, a metric, a fact…`}
      onCommit={(next) => {
        if (next) void navigate({ href: allKnowledgeHref(next) })
      }}
    />
  )
}

function SearchExamples({ examples }: { examples: string[] }) {
  return (
    <>
      Try{' '}
      {examples.map((example, i) => (
        <span key={example}>
          {i === 0 ? '' : i === examples.length - 1 ? ' or ' : ', '}
          <AppLink href={allKnowledgeHref(example)}>{example}</AppLink>
        </span>
      ))}
    </>
  )
}

function WaitingForYou({ items, pending }: { items: ReviewItem[]; pending: boolean }) {
  if (pending)
    return <StateView state="loading" size="inline" message="Loading what waits for you" />
  if (items.length === 0)
    return <StateView state="empty" size="inline" message="Nothing waits for you right now." />
  return (
    <>
      {items.slice(0, WAITING_SHOWN).map((item) => (
        <ListRow
          key={item.key}
          href={item.href}
          mark={<StatusMark compact tone={MARK[item.mark].tone} label={MARK[item.mark].label} />}
          title={item.title}
          sub={item.sub}
        />
      ))}
    </>
  )
}

export function useBrainHomePage(
  api: ApiClient,
  bootstrap: BrainBootstrap,
): Omit<DetailPageProps<TopicShape[]>, 'nav'> {
  const shapes = useTopicShapes(api, bootstrap)
  const review = useReviewItems()
  const brand = brandNames(bootstrap.instance).short
  return {
    query: shapes,
    wide: true,
    header: () => ({
      title: 'Your Brain',
      subtitle: `Everything ${brand} uses when it answers you: your own notes, your company’s knowledge and the definitions behind your numbers.`,
    }),
    sections: (data) => {
      const subjects = subjectsOf(data)
      const examples = searchExamples(subjects)
      const waiting = review.pending ? 0 : review.items.length
      return [
        {
          id: 'search',
          title: `Ask what ${brand} knows`,
          meta: 'Company memory, metrics, terms, data and documents. Results say where each one lives.',
          body: <BrainSearch brand={brand} />,
          footer: examples.length > 0 ? <SearchExamples examples={examples} /> : undefined,
        },
        {
          id: 'map',
          title: 'Your Brain, part by part',
          meta: 'Every part of the Brain and the pages in it. Open a part to see what it holds.',
          body: (
            <BrainPartsMap
              label="Your Brain, part by part"
              bootstrap={bootstrap}
              admin={false}
              subjects={subjects}
              waiting={waiting}
            />
          ),
        },
        {
          id: 'waiting',
          title: 'Waiting for you',
          actions:
            waiting > 0 ? (
              <AppLink href="/knowledge/review">
                {waiting > WAITING_SHOWN
                  ? `All ${formatNumber(waiting)} in Needs review`
                  : 'Open Needs review'}
              </AppLink>
            ) : undefined,
          body: <WaitingForYou items={review.items} pending={review.pending} />,
        },
      ] satisfies DetailSection[]
    },
    loading: 'Loading your Brain',
    failed: <LoadFailed what="your Brain" query={shapes} />,
    notFound: <StateView state="not_found" message="The Brain is not available here." />,
  }
}

function useHealthTiles(api: ApiClient, bootstrap: BrainBootstrap) {
  const score = useBrainScoreSummary(api, bootstrap)
  const pipeline = useQuery({
    queryKey: ['improvement', 'pipeline', 30],
    queryFn: () => improvementApi(api).pipeline(30),
    retry: false,
  })
  const analysis = useMemo(() => sessionAnalysisApi(api), [api])
  const status = useQuery({
    queryKey: ['admin-session-analysis', 'status'],
    queryFn: () => analysis.status(),
    retry: false,
  })
  const summary = useQuery({
    queryKey: ['admin-session-analysis', 'summary', 30, 'all'],
    queryFn: () => analysis.summary(30, 'all'),
    retry: false,
  })
  const tiles: KpiTile[] = []
  const scored = score.data?.score ?? null
  if (brainScoreAvailable(bootstrap) && scored !== null) {
    const change = score.data?.change ?? 0
    tiles.push({
      label: 'Brain Score',
      value: formatNumber(scored),
      href: '/knowledge/score',
      trend:
        change === 0
          ? undefined
          : {
              direction: change > 0 ? 'up' : 'down',
              text: `${change > 0 ? '+' : '−'}${formatNumber(Math.abs(change))} since the last run`,
              goodWhen: 'up',
            },
    })
  }
  const work = pipeline.data?.review_work
  if (work)
    tiles.push({
      label: 'Waiting for a person',
      value: formatNumber(work.waiting_on_person.count),
      footnote: `${pluralize(work.open, 'proposal')} open`,
      href: '/admin/improvement',
    })
  if (status.data)
    tiles.push({
      label: 'Conversations analysed',
      value: formatNumber(status.data.analyzed_count),
      footnote: status.data.waiting_count
        ? `${formatNumber(status.data.waiting_count)} waiting`
        : undefined,
      href: '/admin/session-analysis',
    })
  const use = summary.data?.brain_use
  if (use && use.with_definition > 0)
    tiles.push({
      label: 'Brain used and accepted',
      value: formatPercent(use.used_and_accepted / use.with_definition),
      footnote: `of ${pluralize(use.with_definition, 'conversation with a definition', 'conversations with a definition')}, last 30 days`,
    })
  const pending =
    (brainScoreAvailable(bootstrap) && score.isPending) ||
    pipeline.isPending ||
    status.isPending ||
    summary.isPending
  return { tiles, pending }
}

export function useAdminBrainPage(
  api: ApiClient,
  bootstrap: BrainBootstrap,
): DetailPageProps<TopicShape[]> {
  const shapes = useTopicShapes(api, bootstrap)
  const health = useHealthTiles(api, bootstrap)
  return {
    query: shapes,
    wide: true,
    header: () => ({
      title: 'Brain',
      subtitle:
        'The same map people see, without access limits, plus how well the loop works. Every admin page of the Brain sits under its part.',
    }),
    sections: (data) => [
      {
        id: 'health',
        title: 'Health',
        body:
          health.tiles.length > 0 ? (
            <KpiTiles label="Brain health" tiles={health.tiles} columns={4} />
          ) : health.pending ? (
            <StateView state="loading" size="inline" message="Loading Brain health" />
          ) : (
            <StateView
              state="empty"
              size="inline"
              message="No health numbers yet. They appear once the Brain has analysed conversations."
            />
          ),
      },
      {
        id: 'map',
        title: 'The Brain, part by part',
        meta: 'All domains and all people. Admin pages are listed under the part they belong to.',
        body: (
          <BrainPartsMap
            label="The Brain, part by part"
            bootstrap={bootstrap}
            admin
            subjects={subjectsOf(data)}
            waiting={0}
          />
        ),
      },
    ],
    loading: 'Loading the Brain',
    failed: <LoadFailed what="the Brain" query={shapes} />,
    notFound: <StateView state="not_found" message="The Brain is not available here." />,
  }
}

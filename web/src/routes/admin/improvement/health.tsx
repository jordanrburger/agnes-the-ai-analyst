import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { FactStrip, IndexPage, IndexSection, SectionTabs, ViewTabs } from '../../../patterns'
import { improvementApi } from '../../../features/improvement/api'
import { CheckBudgetNote } from '../../../features/improvement/check-budget'
import { healthFacts } from '../../../features/improvement/health-facts'
import { HelpingSections } from '../../../features/improvement/HelpingSections'
import {
  captureCounts,
  COST_COLUMNS,
  COUNT_COLUMNS,
  counts,
  JUDGEMENT_COLUMNS,
  REVIEWER_JUDGEMENT_COLUMNS,
  signalCounts,
  slice,
  STAGE_COLUMNS,
  totalCost,
  UNBACKED_COLUMNS,
  windowSearch,
  windowTabs,
} from '../../../features/improvement/loop-columns'
import { EmbeddingsNote } from '../../../features/improvement/EmbeddingsNote'
import {
  fiveTabsOn,
  HEALTH_PATH,
  improvementTabs,
  REVIEW_GUIDE_MENU,
  RUNNING_ANCHOR,
} from '../../../features/improvement/paths'
import { UnclampedSubtitle } from '../../../features/improvement/UnclampedSubtitle'

const HEALTH_DAYS = 7
const MERGED_DAYS = 14

const SUBTITLE =
  'Whether the improvement loop is running and what it costs. Numbers cover the last 7, 14 or 30 days unless they say otherwise.'

const MERGED_SUBTITLE =
  'Is it running: the jobs, signals and cost of the improvement loop. Is it helping: proposals approved, checks passed, items delivered, and how conversations an item reached went. Numbers cover the last 7, 14 or 30 days unless they say otherwise.'

function termSearch(raw: Record<string, unknown>): { q?: string } {
  return typeof raw.q === 'string' && raw.q !== '' ? { q: raw.q } : {}
}

function validateSearch(raw: Record<string, unknown>): { days?: number; q?: string } {
  return { ...windowSearch(raw), ...termSearch(raw) }
}

export const Route = createFileRoute('/admin/improvement/health')({
  validateSearch,
  component: HealthRoute,
})

function HealthRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => improvementApi(api), [api])
  const navigate = Route.useNavigate()
  const routed = Route.useSearch()
  const search = useMemo(() => validateSearch(routed), [routed])
  const merged = fiveTabsOn(bootstrap)
  const defaultDays = merged ? MERGED_DAYS : HEALTH_DAYS
  const days = search.days ?? defaultDays
  const [unbackedSearch, setUnbackedSearch] = useState('')
  const pipeline = useQuery({
    queryKey: ['improvement', 'pipeline', days],
    queryFn: () => client.pipeline(days),
  })
  const impact = useQuery({
    queryKey: ['improvement', 'impact', days],
    queryFn: () => client.impact(days),
    enabled: merged,
  })
  const data = pipeline.data
  const failed = pipeline.error ? 'Failed to load: ' + pipeline.error.message : undefined
  const impactFailed = impact.error ? 'Failed to load: ' + impact.error.message : undefined
  const setTerm = (next: string) =>
    void navigate({
      resetScroll: false,
      search: (prev) => ({ ...prev, q: next === '' ? undefined : next }),
      replace: true,
    })

  return (
    <IndexPage
      header={{
        title: 'Improvement',
        subtitle: <UnclampedSubtitle text={merged ? MERGED_SUBTITLE : SUBTITLE} />,
        menu: REVIEW_GUIDE_MENU,
      }}
      tabs={<SectionTabs items={improvementTabs(bootstrap, HEALTH_PATH)} />}
      views={
        <ViewTabs
          views={windowTabs(HEALTH_PATH, defaultDays, { q: search.q })}
          activeId={String(days)}
          onSelect={(id) =>
            void navigate({
              resetScroll: false,
              search: (prev) => ({
                ...prev,
                days: Number(id) === defaultDays ? undefined : Number(id),
              }),
            })
          }
        />
      }
      intro={
        data && !merged ? <FactStrip label="Loop health" facts={healthFacts(data, days)} /> : null
      }
      notice={
        data ? (
          <>
            <CheckBudgetNote pipeline={data} />
            {data.embeddings.available ? null : <EmbeddingsNote />}
          </>
        ) : null
      }
      sections={
        <>
          {merged ? (
            <IndexSection
              title="Is it running"
              anchorId={RUNNING_ANCHOR}
              meta={`last ${days} days`}
              query={slice(pipeline, (d) => [d])}
              body={{
                results: ([d]) =>
                  d ? <FactStrip label="Is it running" facts={healthFacts(d, days)} /> : null,
                messages: { loading: 'Loading loop health', empty: 'No loop health yet.', failed },
              }}
            />
          ) : null}
          <IndexSection
            title="Jobs"
            meta={`last ${days} days`}
            query={slice(pipeline, (d) => d.stages)}
            body={{
              columns: STAGE_COLUMNS,
              rowKey: (row) => row.kind,
              messages: {
                loading: 'Loading jobs',
                empty: `No job has run in the last ${days} days.`,
                failed,
              },
            }}
          />
          <IndexSection
            title={`Cost, last ${days} days`}
            meta={data ? totalCost(data.cost) : undefined}
            query={slice(pipeline, (d) => d.cost)}
            body={{
              columns: COST_COLUMNS,
              rowKey: (row) => row.purpose ?? 'unlabelled',
              messages: {
                loading: 'Loading cost',
                empty: `Nothing spent in the last ${days} days.`,
                failed,
              },
            }}
          />
          <IndexSection
            title="Signals"
            query={slice(pipeline, (d) => signalCounts(d.signals.by_kind))}
            body={{
              columns: COUNT_COLUMNS,
              rowKey: (row) => row.name,
              messages: {
                loading: 'Loading signals',
                empty: `No signal in the last ${days} days.`,
                failed,
              },
            }}
          />
          <IndexSection
            title="Memory signals from conversations"
            query={slice(pipeline, (d) => captureCounts(d.captures))}
            body={{
              columns: COUNT_COLUMNS,
              rowKey: (row) => row.name,
              messages: {
                loading: 'Loading memory signals from conversations',
                empty: 'No conversation was captured in this window.',
                failed,
              },
            }}
          />
          <IndexSection
            title="Open memory proposals whose evidence no stored signal backs"
            meta={
              data && data.unbacked_evidence.count > data.unbacked_evidence.proposals.length
                ? `oldest ${data.unbacked_evidence.proposals.length} of ${data.unbacked_evidence.count}`
                : undefined
            }
            query={slice(pipeline, (d) => d.unbacked_evidence.proposals)}
            nothingFound={
              data && data.unbacked_evidence.count > data.unbacked_evidence.proposals.length
                ? `No match among the oldest ${data.unbacked_evidence.proposals.length} listed. ${data.unbacked_evidence.count} proposals need review in all; the rest appear as these are decided.`
                : undefined
            }
            search={{
              label: 'Search proposals',
              value: unbackedSearch,
              onChange: setUnbackedSearch,
              searchText: (row) => row.subject,
            }}
            body={{
              columns: UNBACKED_COLUMNS,
              rowKey: (row) => row.id,
              messages: {
                loading: 'Loading proposals whose evidence no stored signal backs',
                empty:
                  'Every open proposal’s conversation evidence is backed by a stored signal. Review any proposal listed here before switching the approval policy to auto.',
                failed,
              },
            }}
          />
          <IndexSection
            title="Reviewer judgement"
            query={slice(pipeline, (d) => d.judgement)}
            body={{
              columns: data?.honest_numbers ? REVIEWER_JUDGEMENT_COLUMNS : JUDGEMENT_COLUMNS,
              rowKey: (row) => row.signal_kind,
              messages: {
                loading: 'Loading reviewer judgement',
                empty: 'No proposal was decided in this window.',
                failed,
              },
            }}
          />
          <IndexSection
            title="Notes imported from Keboola Kai"
            meta="all time"
            query={slice(pipeline, (d) =>
              d.kai.active + d.kai.withdrawn === 0
                ? []
                : counts({
                    'Active, approved in Kai': d.kai.active,
                    'Withdrawn, removed in Kai': d.kai.withdrawn,
                  }),
            )}
            body={{
              columns: COUNT_COLUMNS,
              rowKey: (row) => row.name,
              messages: {
                loading: 'Loading Kai notes',
                empty:
                  'No notes imported. Kai is the assistant inside Keboola projects; knowledge approved there is imported here as memory signals.',
                failed,
              },
            }}
          />
          {merged ? (
            <HelpingSections
              impact={impact}
              failed={impactFailed}
              fixShown={data ? !data.embeddings.available : false}
              days={days}
              term={search.q ?? ''}
              onTermChange={setTerm}
            />
          ) : null}
        </>
      }
    />
  )
}

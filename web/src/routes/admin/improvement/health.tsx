import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { FactStrip, IndexPage, IndexSection, SectionTabs, ViewTabs } from '../../../patterns'
import { improvementApi } from '../../../features/improvement/api'
import { CheckBudgetNote } from '../../../features/improvement/check-budget'
import {
  captureCounts,
  COST_COLUMNS,
  COUNT_COLUMNS,
  counts,
  JUDGEMENT_COLUMNS,
  money,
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
  HEALTH_PATH,
  improvementTabs,
  REVIEW_GUIDE_MENU,
} from '../../../features/improvement/paths'
import { UnclampedSubtitle } from '../../../features/improvement/UnclampedSubtitle'

const DEFAULT_DAYS = 7

const SUBTITLE =
  'Whether the improvement loop is running and what it costs. Numbers cover the last 7, 14 or 30 days unless they say otherwise.'

export const Route = createFileRoute('/admin/improvement/health')({
  validateSearch: (raw: Record<string, unknown>) => windowSearch(raw),
  component: HealthRoute,
})

function HealthRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => improvementApi(api), [api])
  const navigate = Route.useNavigate()
  const days = Route.useSearch().days ?? DEFAULT_DAYS
  const [unbackedSearch, setUnbackedSearch] = useState('')
  const pipeline = useQuery({
    queryKey: ['improvement', 'pipeline', days],
    queryFn: () => client.pipeline(days),
  })
  const data = pipeline.data
  const signalsTotal = data
    ? Object.values(data.signals.by_kind).reduce((sum, n) => sum + n, 0)
    : undefined
  const failed = pipeline.error ? 'Failed to load: ' + pipeline.error.message : undefined

  return (
    <IndexPage
      header={{
        title: 'Improvement',
        subtitle: <UnclampedSubtitle text={SUBTITLE} />,
        menu: REVIEW_GUIDE_MENU,
      }}
      tabs={<SectionTabs items={improvementTabs(bootstrap, HEALTH_PATH)} />}
      views={
        <ViewTabs
          views={windowTabs(HEALTH_PATH, DEFAULT_DAYS)}
          activeId={String(days)}
          onSelect={(id) =>
            void navigate({
              resetScroll: false,
              search: { days: Number(id) === DEFAULT_DAYS ? undefined : Number(id) },
            })
          }
        />
      }
      intro={
        data ? (
          <FactStrip
            label="Loop health"
            facts={[
              {
                label: `Signals stored, last ${days} days`,
                value: signalsTotal ?? 0,
                hint: `Memory signals stored in the last ${days} days from every source, including notes imported from Keboola Kai.`,
              },
              {
                label: `Stored from conversations, last ${days} days`,
                value: `${data.captures.stored} of ${data.captures.refs}`,
                hint: 'Of the knowledge references found in conversations, how many were stored. The breakdown is under Memory signals from conversations.',
              },
              {
                label: 'Proposals made, still open',
                value: data.proposals_open,
                hint: `Memory proposals created in the last ${days} days that nobody has decided yet.`,
              },
              {
                label: 'Proposals with unbacked evidence',
                value: data.unbacked_evidence.count,
                hint: 'Open proposals whose conversation evidence no stored signal backs. Review them before switching approval to automatic.',
              },
              {
                label: 'Memory checks today',
                value: `${money(data.check_spent_today_usd)} of ${money(data.check_budget_usd)}`,
              },
              {
                label: 'Memory search',
                value: data.embeddings.available ? 'By meaning' : 'Keywords only',
                hint: data.embeddings.available
                  ? 'The embeddings add-on is installed, so memory search matches meaning, not just words.'
                  : 'Embeddings are unavailable (the add-on is missing or its model failed to load), so memory search matches words only.',
              },
            ]}
          />
        ) : null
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
              columns: JUDGEMENT_COLUMNS,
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
        </>
      }
    />
  )
}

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
  slice,
  STAGE_COLUMNS,
  UNBACKED_COLUMNS,
  windowSearch,
  windowTabs,
} from '../../../features/improvement/loop-columns'
import { HEALTH_PATH, improvementTabs } from '../../../features/improvement/paths'

const DEFAULT_DAYS = 7
const SUBTITLE =
  'Whether the improvement loop is running: each job’s last run, what memory costs, the signals arriving, how many memory signals found in conversations were stored or dropped, open proposals whose evidence no stored signal backs, and how reviewers judged each kind of signal.'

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
  const openTotal = data?.judgement.reduce((sum, row) => sum + row.open, 0)
  const failed = pipeline.error ? 'Failed to load: ' + pipeline.error.message : undefined

  return (
    <IndexPage
      header={{ title: 'Improvement', subtitle: SUBTITLE }}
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
      notice={data ? <CheckBudgetNote pipeline={data} /> : null}
      intro={
        data ? (
          <FactStrip
            label="Loop health"
            facts={[
              { label: `Signals, last ${days} days`, value: signalsTotal ?? 0 },
              {
                label: 'Memory signals stored',
                value: `${data.captures.stored} of ${data.captures.refs}`,
              },
              { label: 'Proposals opened and still open', value: openTotal ?? 0 },
              {
                label: 'Open proposals to review before auto-approval',
                value: data.unbacked_evidence.count,
              },
              {
                label: 'Memory checks today',
                value: `${money(data.check_spent_today_usd)} of ${money(data.check_budget_usd)}`,
              },
              {
                label: 'Embeddings',
                value: data.embeddings.available ? 'on' : `${data.embeddings.fallback} fallback`,
              },
            ]}
          />
        ) : null
      }
      sections={
        <>
          <IndexSection
            title="Runs"
            query={slice(pipeline, (d) => d.stages)}
            body={{
              columns: STAGE_COLUMNS,
              rowKey: (row) => row.kind,
              messages: { loading: 'Loading runs', empty: 'No job has run yet.', failed },
            }}
          />
          <IndexSection
            title="Cost"
            query={slice(pipeline, (d) => d.cost)}
            body={{
              columns: COST_COLUMNS,
              rowKey: (row) => row.purpose ?? 'unlabelled',
              messages: { loading: 'Loading cost', empty: 'Nothing spent in this window.', failed },
            }}
          />
          <IndexSection
            title="Signals"
            query={slice(pipeline, (d) => counts(d.signals.by_kind))}
            body={{
              columns: COUNT_COLUMNS,
              rowKey: (row) => row.name,
              messages: { loading: 'Loading signals', empty: 'No signal in this window.', failed },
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
            title="Kai notes"
            query={slice(pipeline, (d) =>
              counts({ active: d.kai.active, withdrawn: d.kai.withdrawn }),
            )}
            body={{
              columns: COUNT_COLUMNS,
              rowKey: (row) => row.name,
              messages: { loading: 'Loading Kai notes', empty: 'No Kai note imported.', failed },
            }}
          />
        </>
      }
    />
  )
}

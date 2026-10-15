import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useMemo } from 'react'
import { FactStrip, IndexPage, IndexSection, SectionTabs, ViewTabs } from '../../../patterns'
import { improvementApi } from '../../../features/improvement/api'
import {
  captureCounts,
  COST_COLUMNS,
  COUNT_COLUMNS,
  counts,
  JUDGEMENT_COLUMNS,
  money,
  slice,
  STAGE_COLUMNS,
  windowSearch,
  windowTabs,
} from '../../../features/improvement/loop-columns'
import { HEALTH_PATH, improvementTabs } from '../../../features/improvement/paths'

const DEFAULT_DAYS = 7
const SUBTITLE =
  'Whether the improvement loop is running: each job’s last run, what memory costs, the signals arriving, how many lessons found in conversations were stored as memory signals or dropped, and how reviewers judged each kind of signal.'

export const Route = createFileRoute('/admin/improvement/health')({
  validateSearch: (raw: Record<string, unknown>) => windowSearch(raw),
  component: HealthRoute,
})

function HealthRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => improvementApi(api), [api])
  const navigate = Route.useNavigate()
  const days = Route.useSearch().days ?? DEFAULT_DAYS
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
      intro={
        data ? (
          <FactStrip
            label="Loop health"
            facts={[
              { label: `Signals, last ${days} days`, value: signalsTotal ?? 0 },
              {
                label: 'Lessons stored as memory signals',
                value: `${data.captures.stored} of ${data.captures.refs}`,
              },
              { label: 'Proposals opened and still open', value: openTotal ?? 0 },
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
            title="Lessons from conversations"
            query={slice(pipeline, (d) => captureCounts(d.captures))}
            body={{
              columns: COUNT_COLUMNS,
              rowKey: (row) => row.name,
              messages: {
                loading: 'Loading lessons from conversations',
                empty: 'No conversation was captured in this window.',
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

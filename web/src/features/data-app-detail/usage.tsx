import { useMemo, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { humanError } from '../../api/errorMessages'
import {
  ChartTile,
  FactList,
  KpiTiles,
  ListSearch,
  LongList,
  NothingFound,
  StateView,
  Timestamp,
  type Fact,
  type KpiTile,
} from '../../patterns'
import type { FormSections } from '../../patterns/FormPage'
import { toast } from '../../patterns/toast'
import { dataAppDetailApi } from './api'
import { DETAIL_QUERY_KEY, USAGE_QUERY_KEY } from './keys'
import { usageTrackingOf, type DataAppDetail, type DataAppUsage } from './types'
import { pluralize } from '../../patterns/pluralize'
import { formatPercent } from '../../patterns/numberFormat'
import { QUICK_FILTER_THRESHOLD, matchesAllTerms } from '../../patterns/quickFilter'

const USAGE_DAYS = 14

const TRACKING_HELP =
  'Records who opened the app and when, at most once per person per 15 minutes, never what they did in it. Only the owner, collaborators and admins see who opened it, and people who use the app should be told that their opens are recorded.'

function errMessage(error: unknown): string {
  return humanError(error)
}

function pluralOpens(n: number): string {
  return pluralize(n, 'open')
}

function UsageReport({ usage }: { usage: DataAppUsage }) {
  const { summary } = usage
  const tiles: KpiTile[] = [
    { label: 'Opens', value: summary.opens, footnote: `Last ${usage.days} days` },
    { label: 'People', value: summary.unique_viewers, footnote: 'Different people who opened it' },
    {
      label: 'Last opened',
      value: <Timestamp value={summary.last_opened_at} empty="Never" />,
    },
  ]
  const viewers: Fact[] = usage.viewers.map((viewer) => ({
    key: viewer.user_id,
    label: viewer.email ?? viewer.name,
    value: (
      <>
        {pluralOpens(viewer.opens)}, last <Timestamp value={viewer.last_opened_at} />
      </>
    ),
  }))
  const paths: Fact[] = (usage.paths ?? []).map((entry) => ({
    key: entry.path,
    label: entry.path,
    value: (
      <>
        {pluralOpens(entry.opens)}, {pluralize(entry.unique_viewers, 'person', 'people')} (
        {formatPercent(entry.share)}), last <Timestamp value={entry.last_opened_at} />
      </>
    ),
  }))
  return (
    <>
      <KpiTiles label="Usage summary" tiles={tiles} columns={3} />
      <ChartTile
        title="Opens per day"
        label={`Opens per day in the last ${usage.days} days`}
        kind="bar"
        data={usage.daily}
        xKey="day"
        series={[{ dataKey: 'opens', name: 'Opens' }]}
        height={160}
        empty="No opens recorded in this period."
      />
      {paths.length > 0 && (
        <section aria-label="Opens per page" style={{ display: 'grid', gap: 8 }}>
          <h3 className="tw:m-0 tw:text-sm tw:font-semibold">Pages</h3>
          <PagesList paths={paths} />
        </section>
      )}
      {viewers.length > 0 && (
        <section aria-label="Who opened the app" style={{ display: 'grid', gap: 8 }}>
          <h3 className="tw:m-0 tw:text-sm tw:font-semibold">Who opened it</h3>
          <FactList facts={viewers} />
        </section>
      )}
    </>
  )
}

function PagesList({ paths }: { paths: Fact[] }) {
  const [term, setTerm] = useState('')
  const noun = { one: 'page', other: 'pages' }
  return (
    <>
      {paths.length > QUICK_FILTER_THRESHOLD && (
        <ListSearch count={paths.length} noun={noun} value={term} onChange={setTerm} />
      )}
      <LongList
        rows={paths}
        term={term}
        noun={noun}
        searchFrom={QUICK_FILTER_THRESHOLD}
        matches={(fact, query) => matchesAllTerms(fact.label, query)}
      >
        {(visible, state) =>
          state === 'nothing_found' ? (
            <NothingFound term={term} filtered={false} where="in this app's pages" onClear={() => setTerm('')} />
          ) : (
            <FactList facts={visible} />
          )
        }
      </LongList>
    </>
  )
}

export function UsageSection({
  api,
  app,
  form,
}: {
  api: ApiClient
  app: DataAppDetail
  form: FormSections
}) {
  const client = useMemo(() => dataAppDetailApi(api), [api])
  const queryClient = useQueryClient()
  const tracking = usageTrackingOf(app)
  const usage = useQuery({
    queryKey: USAGE_QUERY_KEY(app.slug),
    queryFn: () => client.usage(app.slug, USAGE_DAYS),
    retry: false,
  })

  const report = usage.isPending ? (
    <StateView state="loading" message="Loading usage…" />
  ) : usage.isError ? (
    <StateView state="failed" message={errMessage(usage.error)} />
  ) : usage.data.summary.opens > 0 ? (
    <UsageReport usage={usage.data} />
  ) : (
    <StateView
      state="empty"
      message={
        tracking
          ? 'Nobody has opened the app since tracking was turned on.'
          : 'No opens recorded yet. Turn on usage tracking to see who opens this app.'
      }
    />
  )

  return (
    <div style={{ display: 'grid', gap: 16 }}>
      {form.body(
        {
          id: 'usage',
          title: 'Usage tracking',
          submitLabel: 'Save',
          disableSubmitUntilDirty: true,
          fields: [
            {
              kind: 'toggle',
              name: 'usage_tracking',
              label: 'Record who opens this app',
              help: TRACKING_HELP,
            },
          ],
          values: { usage_tracking: tracking },
          onSubmit: async (values) => {
            const enabled = values.usage_tracking === true
            await client.setUsageTracking(app.slug, enabled)
            toast(enabled ? 'Usage tracking is on' : 'Usage tracking is off', 'success')
            await queryClient.invalidateQueries({ queryKey: DETAIL_QUERY_KEY(app.slug) })
            await queryClient.invalidateQueries({ queryKey: USAGE_QUERY_KEY(app.slug) })
          },
        },
        app.slug,
      )}
      {report}
    </div>
  )
}

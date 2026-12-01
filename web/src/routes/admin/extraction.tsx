import { AppLink } from '../../patterns/AppLink'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo, useState } from 'react'
import { ApiError } from '../../api/errors'
import { sectionTabsFor } from '../../bootstrap'
import {
  ConfirmAction,
  dayAfter,
  FactStrip,
  IndexPage,
  IndexSection,
  KpiTiles,
  Note,
  RowActions,
  SectionTabs,
  ViewTabs,
  type RowAction,
} from '../../patterns'
import { toast } from '../../patterns/toast'
import { extractionApi, type ActionResult } from '../../features/admin-extraction/api'
import {
  EXTENSION_COLUMNS,
  FLEET_COLUMNS,
  REASON_COLUMNS,
  extensionSearchText,
  fleetSearchText,
  reasonSearchText,
} from '../../features/admin-extraction/columns'
import { BreakdownControls } from '../../features/admin-extraction/BreakdownControls'
import { CompletenessPanel } from '../../features/admin-extraction/CompletenessPanel'
import { fmtCost, fmtNum, fmtRate } from '../../features/admin-extraction/format'
import type { FleetRow, ProviderCondition, Scope } from '../../features/admin-extraction/types'
import { humanError } from '../../api/errorMessages'
import { useValidatedSearch } from '../../useValidatedSearch'

const FLEET_KEY = ['admin-extraction', 'fleet'] as const
const BREAKDOWN_KEY = ['admin-extraction', 'breakdown'] as const
const REFRESH_MS = 5000

const retryUnlessRefused = (failures: number, error: unknown) =>
  failures < 1 && !(error instanceof ApiError && error.status >= 400 && error.status < 500)

interface ExtractionSearch {
  scope?: 'all'
  connection?: string
  since?: string
  until?: string
  q?: string
  type?: string
  reason?: string
}

function validateSearch(raw: Record<string, unknown>): ExtractionSearch {
  const text = (value: unknown) => (typeof value === 'string' && value !== '' ? value : undefined)
  const connection = text(raw.connection)
  const since = text(raw.since)
  const until = text(raw.until)
  const q = text(raw.q)
  const type = text(raw.type)
  const reason = text(raw.reason)
  return {
    ...(raw.scope === 'all' && { scope: 'all' as const }),
    ...(connection && { connection }),
    ...(since && { since }),
    ...(until && { until }),
    ...(q && { q }),
    ...(type && { type }),
    ...(reason && { reason }),
  }
}

export const Route = createFileRoute('/admin/extraction')({
  validateSearch,
  component: AdminExtractionRoute,
})

function conditionText(condition: ProviderCondition): string {
  if (condition.message) return condition.message
  const where = [condition.provider, condition.model, condition.region].filter(Boolean).join(' / ')
  const retry =
    condition.retry_after_s != null
      ? ` Retry in ${Math.ceil(condition.retry_after_s / 60)} min.`
      : ''
  return `${condition.reason || 'Provider limit'}${where ? ` (${where})` : ''}.${retry}`
}

function queuedMessage(label: string, result: ActionResult): string {
  return result.queuedCount != null ? `${label}: ${result.queuedCount} queued` : `${label}: queued`
}

function AdminExtractionRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => extractionApi(api), [api])
  const queryClient = useQueryClient()
  const navigate = Route.useNavigate()
  const search = useValidatedSearch(Route)
  const scope: Scope = search.scope === 'all' ? 'all' : 'active'
  const connection = search.connection ?? null
  const since = search.since ?? ''
  const until = search.until ?? ''
  const fleetFilter = search.q ?? ''
  const typeFilter = search.type ?? ''
  const reasonFilter = search.reason ?? ''
  const [panelRow, setPanelRow] = useState<FleetRow | null>(null)
  const [cancelling, setCancelling] = useState<FleetRow | null>(null)

  useEffect(() => {
    document.title = `Extraction — ${bootstrap.instance.name}`
  }, [bootstrap.instance.name])

  const fleet = useQuery({
    queryKey: [...FLEET_KEY, scope],
    queryFn: () => client.fleet(scope),
    refetchInterval: REFRESH_MS,
    retry: retryUnlessRefused,
  })
  const allConnections = useQuery({
    queryKey: [...FLEET_KEY, 'all'],
    queryFn: () => client.fleet('all'),
    retry: retryUnlessRefused,
  })
  const breakdown = useQuery({
    queryKey: [...BREAKDOWN_KEY, connection, since, until],
    queryFn: () => client.breakdown(connection as string, since, until && dayAfter(until)),
    enabled: connection !== null,
    refetchInterval: REFRESH_MS,
    retry: retryUnlessRefused,
  })

  const refresh = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: FLEET_KEY }),
      queryClient.invalidateQueries({ queryKey: BREAKDOWN_KEY }),
    ])
  const act = useMutation({
    mutationFn: ({ run }: { label: string; run: () => Promise<ActionResult | void> }) => run(),
    onSuccess: (result, { label }) => {
      toast(result ? queuedMessage(label, result) : `${label}: done`, 'success')
      return refresh()
    },
    onError: (e: Error, { label }) => toast(`${label} failed: ${humanError(e)}`, 'error'),
  })

  const setSearch = (patch: Partial<ExtractionSearch>) =>
    void navigate({
      search: (prev) => validateSearch({ ...prev, ...patch }),
      replace: true,
      resetScroll: false,
    })

  const rows = fleet.data?.connections
  const connectionItems = (allConnections.data?.connections ?? [])
    .map((row) => ({
      value: row.connection_id,
      label: row.connection_name || row.connection_id,
    }))
    .sort((a, b) => a.label.localeCompare(b.label))
  const totals = fleet.data?.totals
  const jobs = fleet.data?.jobs ?? {}
  const jobFacts = Object.entries(jobs).map(([kind, counts]) => ({
    label: kind,
    value: `${counts.running ?? 0} running · ${counts.queued ?? 0} queued`,
  }))
  const facts = totals
    ? [
        {
          label: 'Est. cost',
          value: fmtCost(totals.estimated_cost_usd),
          hint: totals.cost_note || undefined,
        },
        ...jobFacts,
      ]
    : jobFacts

  const rowActions = (row: FleetRow) => {
    const id = row.connection_id
    const actions: RowAction[] = [
      { label: 'Completeness', onClick: () => setPanelRow(row) },
      { label: 'Breakdown', onClick: () => setSearch({ connection: id }) },
    ]
    const live = row.run?.stored_status === 'running'
    const outcome = row.run?.outcome
    if ((outcome === 'running' || outcome === 'stalled') && row.run?.id) {
      actions.push({ label: 'Cancel', tone: 'danger', onClick: () => setCancelling(row) })
    } else {
      actions.push({
        label: 'Re-run',
        disabled: live || act.isPending,
        disabledReason: live ? 'Wait for the current run to finish.' : undefined,
        onClick: () => act.mutate({ label: 'Re-run', run: () => client.rerun(id) }),
      })
    }
    if (row.failed_items_count) {
      actions.push({
        label: `Retry failed (${row.failed_items_count})`,
        disabled: live || act.isPending,
        disabledReason: live ? 'Wait for the current run to finish.' : undefined,
        onClick: () => act.mutate({ label: 'Retry failed', run: () => client.retryFailed(id) }),
      })
    }
    if (row.empty_items_count) {
      actions.push({
        label: `Retry empty (${row.empty_items_count})`,
        disabled: live || act.isPending,
        disabledReason: live ? 'Wait for the current run to finish.' : undefined,
        onClick: () => act.mutate({ label: 'Retry empty', run: () => client.retryEmpty(id) }),
      })
    }
    return <RowActions actions={actions} />
  }

  const recon = breakdown.data?.reconciliation
  const runs = breakdown.data?.runs
  const reconQuery = {
    data: recon
      ? [
          { label: 'Files seen', value: recon.seen },
          { label: 'Indexed', value: recon.indexed },
          { label: 'Accounted for', value: recon.accounted_for },
          { label: 'Unexplained', value: recon.unexplained },
        ]
      : undefined,
    isPending: connection !== null && breakdown.isPending,
    isError: breakdown.isError,
    error: breakdown.error,
  }
  const failureNote = breakdown.data?.failures.truncated
    ? `Showing the first ${fmtNum(breakdown.data.failures.listed)} failures.`
    : null

  return (
    <IndexPage
      header={{
        title: 'Data',
        subtitle: (
          <>
            One screen for every SharePoint connection's crawl and fact-graph pass: is it on pace,
            is anything stuck, what is it costing. Connections live at{' '}
            <AppLink href="/admin/data-sources">Sources</AppLink>.
          </>
        ),
      }}
      tabs={<SectionTabs items={sectionTabsFor(bootstrap, '/admin/extraction')} />}
      views={
        <ViewTabs
          views={[
            { id: 'active', label: 'Active runs', href: '/admin/extraction' },
            { id: 'all', label: 'All connections', href: '/admin/extraction?scope=all' },
          ]}
          activeId={scope}
          onSelect={(id) => setSearch({ scope: id === 'all' ? 'all' : undefined })}
        />
      }
      notice={
        <>
          {(fleet.data?.conditions ?? []).map((condition, index) => (
            <Note key={index} tone="warn">
              {conditionText(condition)}
            </Note>
          ))}
          {totals ? (
            <KpiTiles
              label="Fleet totals"
              tiles={[
                { label: 'Active runs', value: fmtNum(totals.active) },
                { label: 'Files/min', value: fmtRate(totals.files_per_min) },
                { label: 'Facts docs done', value: fmtNum(totals.facts_docs_done) },
                { label: 'Stuck', value: fmtNum(totals.stuck) },
              ]}
              columns={4}
            />
          ) : null}
          <FactStrip label="Cost and background jobs" facts={facts} />
        </>
      }
      sections={
        <>
          <IndexSection
            title="Fleet"
            query={{
              data: rows,
              isPending: fleet.isPending,
              isError: fleet.isError,
              error: fleet.error,
            }}
            toolbarLabel="Search connections"
            search={{
              label: 'Filter connections',
              placeholder: 'Filter connections…',
              value: fleetFilter,
              onChange: (value: string) => setSearch({ q: value }),
              searchText: fleetSearchText,
            }}
            count={{ noun: 'connection' }}
            body={{
              columns: FLEET_COLUMNS,
              rowKey: (row) => row.connection_id,
              rowActions,
              messages: {
                loading: 'Loading…',
                empty:
                  scope === 'active'
                    ? 'No extraction is running right now.'
                    : 'No SharePoint connections.',
                nothingFound: 'No matches.',
                failed:
                  fleet.error instanceof Error
                    ? 'Failed to load extraction runs: ' + fleet.error.message
                    : undefined,
              },
            }}
          />
          <IndexSection
            title="Extraction breakdown"
            meta={
              runs
                ? `${fmtNum(runs.considered)} runs (${fmtNum(runs.with_report)} with report, ${fmtNum(runs.progress_only)} progress only)`
                : undefined
            }
            actions={
              <BreakdownControls
                connections={connectionItems}
                connection={connection}
                since={since}
                until={until}
                onChange={setSearch}
              />
            }
            query={reconQuery}
            body={{
              columns: [
                { id: 'label', header: 'Reconciliation', cell: (row) => row.label },
                { id: 'value', header: 'Files', cell: (row) => fmtNum(row.value) },
              ],
              rowKey: (row) => row.label,
              messages: {
                loading: 'Loading…',
                empty: 'Pick a connection to see its breakdown.',
                failed:
                  breakdown.error instanceof Error
                    ? 'Failed to load breakdown: ' + breakdown.error.message
                    : undefined,
              },
            }}
          />
          {connection !== null ? (
            <>
              <IndexSection
                title="By file type"
                query={{
                  data: breakdown.data?.by_extension,
                  isPending: breakdown.isPending,
                  isError: breakdown.isError,
                  error: breakdown.error,
                }}
                toolbarLabel="Search file types"
                search={{
                  label: 'Filter file types',
                  placeholder: 'Filter file types…',
                  value: typeFilter,
                  onChange: (value: string) => setSearch({ type: value }),
                  searchText: extensionSearchText,
                }}
                count={{ noun: 'type' }}
                body={{
                  columns: EXTENSION_COLUMNS,
                  rowKey: (row) => row.extension,
                  messages: {
                    loading: 'Loading…',
                    empty: 'No files recorded.',
                    nothingFound: 'No matches.',
                  },
                }}
              />
              <IndexSection
                title="Failures by reason"
                meta={failureNote}
                query={{
                  data: breakdown.data?.failures.by_reason,
                  isPending: breakdown.isPending,
                  isError: breakdown.isError,
                  error: breakdown.error,
                }}
                toolbarLabel="Search failure reasons"
                search={{
                  label: 'Filter failure reasons',
                  placeholder: 'Filter reasons…',
                  value: reasonFilter,
                  onChange: (value: string) => setSearch({ reason: value }),
                  searchText: reasonSearchText,
                }}
                count={{ noun: 'reason' }}
                body={{
                  columns: REASON_COLUMNS,
                  rowKey: (row) => row.reason,
                  messages: {
                    loading: 'Loading…',
                    empty: 'No failures.',
                    nothingFound: 'No matches.',
                  },
                }}
              />
            </>
          ) : null}
        </>
      }
    >
      <CompletenessPanel api={api} row={panelRow} onClose={() => setPanelRow(null)} />
      <ConfirmAction
        open={cancelling !== null}
        title="Cancel this run?"
        body={`The running extraction for ${cancelling?.connection_name || cancelling?.connection_id || ''} stops at its next checkpoint.`}
        confirmLabel="Cancel run"
        busyLabel="Cancelling…"
        busy={act.isPending}
        onCancel={() => setCancelling(null)}
        onConfirm={() => {
          const runId = cancelling?.run?.id
          if (!runId) return
          act.mutate({ label: 'Cancel', run: () => client.cancel(runId) })
          setCancelling(null)
        }}
      />
    </IndexPage>
  )
}

import {
  Button,
  ButtonInline,
  Checkbox,
  Collapsible,
  FormGroup,
  Label,
  TextInput,
  Tooltip,
} from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { Fragment, useEffect, useRef, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import {
  CollapsibleList,
  ConfirmAction,
  DialogShell,
  FactList,
  Note,
  byUrgency,
  type NoteItem,
  SidePanelSection,
  StateView,
  StatusMark,
  Timestamp,
  type Fact,
} from '../../patterns'
import { momentText } from '../../patterns/moment'
import { toast } from '../../patterns/toast'
import { CompletenessPanel } from '../admin-extraction/CompletenessPanel'
import type { AdminDataSourcesClient } from './api'
import { ShardPreviewDialog } from './SharePointSettings'
import {
  EMPTY_RUN_NOW,
  STATUS_POLL_IDLE_MS,
  STATUS_POLL_RUNNING_MS,
  REJECTION_CATEGORIES,
  claimExtractionBusy,
  contentSyncStale,
  crawlQueued,
  factsLines,
  rejectionGroups,
  runDiagnostics,
  runItemGroups,
  shardRows,
  spentByStage,
  type RejectionCategory,
  statusVersion,
  triggerText,
  extractionUnreadyText,
  factsUnreadyText,
  isFactsPhase,
  liveLine,
  runClock,
  notIndexedRows,
  notIndexedTotal,
  retryDelay,
  runNowBody,
  runSummary,
  runTone,
  spentUsd,
  type NotIndexedAction,
  type RunNowForm,
  type SpRun,
  type SpStatus,
} from './spOps'
import type { DataSource } from './types'
import { formatNumber, formatUsd } from '../../patterns/numberFormat'
import { pluralWord } from '../../patterns/pluralize'

function message(error: unknown, fallback: string): string {
  if (error instanceof ApiError && error.detail && typeof error.detail === 'object') {
    const detail = error.detail as { message?: unknown; error?: unknown; job_id?: unknown }
    if (detail.error === 'facts_extraction_already_running')
      return `A claim extraction pass is already running for this connection${typeof detail.job_id === 'string' ? ` (job ${detail.job_id})` : ''}.`
    if (typeof detail.message === 'string') return detail.message
    if (typeof detail.error === 'string') return detail.error
  }
  return error instanceof Error && error.message ? error.message : fallback
}

const isPgOnly = (error: unknown) => error instanceof ApiError && error.status === 501

const RUN_OPTIONS: { key: keyof RunNowForm; label: (s: SpStatus | undefined) => string }[] = [
  { key: 'resync', label: () => 'List every folder again' },
  {
    key: 'retry_failed',
    label: (s) => `Retry documents that failed (${s?.failed_items_count ?? 0})`,
  },
  {
    key: 'retry_empty',
    label: (s) => `Retry documents that came back empty — scans (${s?.empty_items_count ?? 0})`,
  },
  {
    key: 'force_reprocess',
    label: () =>
      'Re-process every document — downloads, converts and re-extracts all indexed documents.',
  },
  { key: 'force_replan', label: () => 'Re-balance the shards (no re-download)' },
]

type Confirm = 'stop' | 'cancel' | null

interface Props {
  source: DataSource
  client: AdminDataSourcesClient
  api: ApiClient
}

const RUN_NOW_DOCUMENT_MODE =
  'The content sync keeps documents current. Run now walks every library once by hand.'

export function SharePointOps({ source, client, api }: Props) {
  const id = source.id
  const queryClient = useQueryClient()
  const statusKey = ['admin-data-sources', 'sp-status', id] as const
  const status = useQuery({
    queryKey: statusKey,
    queryFn: () => client.spStatus(id),
    refetchInterval: (q) =>
      isPgOnly(q.state.error)
        ? false
        : q.state.data?.running
          ? STATUS_POLL_RUNNING_MS
          : STATUS_POLL_IDLE_MS,
    retry: (failures, error) => !isPgOnly(error) && failures < 3,
    retryDelay,
  })
  const facts = useQuery({
    queryKey: ['admin-data-sources', 'sp-facts-counts', id],
    queryFn: () => client.spFactsCounts(id),
    retry: false,
  })
  const [runNowOpen, setRunNowOpen] = useState(false)
  const [form, setForm] = useState<RunNowForm>(EMPTY_RUN_NOW)
  const [formError, setFormError] = useState<string | null>(null)
  const [confirm, setConfirm] = useState<Confirm>(null)
  const [confirmError, setConfirmError] = useState<string | null>(null)
  const [reread, setReread] = useState<{
    documents: number
    estimatedCostUsd: number | null
  } | null>(null)
  const [busy, setBusy] = useState(false)
  const [stopping, setStopping] = useState(false)
  const [completenessOpen, setCompletenessOpen] = useState(false)
  const [shardsOpen, setShardsOpen] = useState(false)

  useEffect(() => {
    setRunNowOpen(false)
    setConfirm(null)
    setForm(EMPTY_RUN_NOW)
    setStopping(false)
    setCompletenessOpen(false)
  }, [id])

  const data = status.data
  const running = data?.running ?? null
  const documentMode = Boolean(data?.content_sync)
  const queued = data ? crawlQueued(data) : false
  const crawlBusy = running !== null || queued
  useEffect(() => {
    if (!crawlBusy) setStopping(false)
  }, [crawlBusy])
  const version = statusVersion(data)
  const seenVersion = useRef(version)
  useEffect(() => {
    if (seenVersion.current === version) return
    seenVersion.current = version
    void queryClient.invalidateQueries({ queryKey: ['admin-data-sources', 'sp-runs', id] })
    void queryClient.invalidateQueries({ queryKey: ['admin-data-sources', 'sp-facts-counts', id] })
    void queryClient.invalidateQueries({ queryKey: ['admin-data-sources'], exact: true })
  }, [version, id, queryClient])

  const refresh = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: statusKey }),
      queryClient.invalidateQueries({ queryKey: ['admin-data-sources', 'sp-runs', id] }),
      queryClient.invalidateQueries({ queryKey: ['admin-data-sources', 'sp-facts-counts', id] }),
      queryClient.invalidateQueries({ queryKey: ['admin-data-sources'], exact: true }),
    ])

  const fs = source.file_source
  const extractionReady = fs?.extraction_ready ?? false
  const factsReady = fs?.facts_extraction_ready ?? false

  const startRun = () => {
    const plan = runNowBody(form)
    if (plan.problem) {
      setFormError(plan.problem)
      return
    }
    setBusy(true)
    client
      .spExtract(id, plan.body)
      .then(async (job) => {
        toast.success('Crawl queued.', job ? { description: `Job ${job}` } : {})
        setRunNowOpen(false)
        setForm(EMPTY_RUN_NOW)
        setFormError(null)
        await refresh()
      })
      .catch((e: unknown) => setFormError(message(e, 'Could not start the crawl.')))
      .finally(() => setBusy(false))
  }

  const retry = (kind: NotIndexedAction) => {
    setBusy(true)
    const work =
      kind === 'retry-empty'
        ? client
            .spRetryEmpty(id)
            .then((n) => `Retry empty queued${n !== null ? ` (${n} queued)` : ''}.`)
        : client.spExtract(id, { retry_failed: true }).then(() => 'Retry failed queued.')
    work
      .then(async (text) => {
        toast.success(text)
        await refresh()
      })
      .catch((e: unknown) => toast.error(`Retry failed: ${message(e, 'unknown error')}`))
      .finally(() => setBusy(false))
  }

  const stopNow = () => {
    setBusy(true)
    client
      .spStop(id)
      .then(async (note) => {
        toast.success(note ?? 'Stop requested — the run will end at its next checkpoint.')
        setStopping(true)
        setConfirm(null)
        setConfirmError(null)
        await refresh()
      })
      .catch((e: unknown) => setConfirmError(`Stop failed: ${message(e, 'unknown error')}`))
      .finally(() => setBusy(false))
  }

  const cancelNow = () => {
    const runId = running?.id
    if (typeof runId !== 'string') return
    setBusy(true)
    client
      .spCancel(runId)
      .then(async () => {
        toast.success('Crawl cancelled.')
        setConfirm(null)
        setConfirmError(null)
        await refresh()
      })
      .catch((e: unknown) => setConfirmError(`Cancel failed: ${message(e, 'unknown error')}`))
      .finally(() => setBusy(false))
  }

  const previewReread = () => {
    setBusy(true)
    client
      .spFactsRereadPreview(id)
      .then((preview) => {
        if (preview.documents > 0) setReread(preview)
        else toast.success('Nothing to re-read: every document is on the current version.')
      })
      .catch((e: unknown) => toast.error(message(e, 'Could not work out the re-read.')))
      .finally(() => setBusy(false))
  }

  const startReread = () => {
    if (!reread) return
    setBusy(true)
    client
      .spFactsReread(id, reread.documents)
      .then(async () => {
        setReread(null)
        setConfirmError(null)
        toast.success('Re-read queued.')
        await refresh()
      })
      .catch((e: unknown) => setConfirmError(message(e, 'Could not start the re-read.')))
      .finally(() => setBusy(false))
  }

  const runFacts = () => {
    setBusy(true)
    client
      .spFactsExtract(id)
      .then(async (job) => {
        toast.success(
          'Claim extraction queued.',
          job ? { description: `Job ${job} — it covers the documents indexed so far.` } : {},
        )
        await refresh()
      })
      .catch((e: unknown) => toast.error(message(e, 'Could not start claim extraction.')))
      .finally(() => setBusy(false))
  }

  const head = crawlBusy ? (
    <>
      {data?.can_stop !== false && (
        <Button
          type="button"
          variant="secondary"
          size="small"
          disabled={stopping || busy}
          onClick={() => setConfirm('stop')}
        >
          {stopping ? 'Stopping…' : 'Stop'}
        </Button>
      )}
      {running?.outcome === 'stalled' && (
        <Button
          type="button"
          variant="secondary"
          size="small"
          disabled={busy}
          onClick={() => setConfirm('cancel')}
        >
          Cancel run
        </Button>
      )}
    </>
  ) : (
    <Tooltip
      tooltip={
        extractionReady
          ? documentMode
            ? RUN_NOW_DOCUMENT_MODE
            : 'Index what changed since the last crawl'
          : undefined
      }
      triggerAsChild
    >
      <Button
        type="button"
        variant="secondary"
        size="small"
        disabled={busy}
        disabledReason={
          extractionReady ? undefined : extractionUnreadyText(fs?.extraction_unready_reason)
        }
        onClick={() => setRunNowOpen(true)}
      >
        Run now
      </Button>
    </Tooltip>
  )

  if (status.isError && !data)
    return (
      <SidePanelSection title="Indexing" end={head}>
        <StateView
          state="failed"
          message={
            isPgOnly(status.error)
              ? 'Run history needs a Postgres backend.'
              : `Couldn't read the crawl state: ${message(status.error, 'unknown error')}`
          }
        />
      </SidePanelSection>
    )
  if (!data)
    return (
      <SidePanelSection title="Indexing">
        <StateView state="loading" message="Loading the run state…" />
      </SidePanelSection>
    )

  const spent = spentUsd(data)
  const last = data.last_completed
  const lastFailed = data.last_failed
  const shownLast =
    lastFailed && (!last || String(lastFailed.started_at) > String(last.started_at))
      ? lastFailed
      : last
  const live =
    liveLine(data) ?? (queued ? 'Queued — waiting for a worker to start the crawl.' : null)
  const clock = runClock(data)
  const indexingFacts: Fact[] = [
    ...(clock
      ? [
          {
            label: 'Current crawl',
            value: (
              <>
                Started <Timestamp value={clock.startedAt} />
                {clock.elapsed ? ` · ${clock.elapsed} elapsed` : ''}
                {clock.asOf && (
                  <>
                    {' · as of '}
                    <Timestamp value={clock.asOf} />
                  </>
                )}
              </>
            ),
          },
        ]
      : []),
    {
      label: 'Indexed',
      value:
        data.indexed_documents === null ? '—' : formatNumber(data.indexed_documents) + ' documents',
    },
    {
      label: 'Not indexed',
      value: formatNumber(notIndexedTotal(data)),
      tone: notIndexedTotal(data) > 0 ? 'warn' : undefined,
    },
    data.content_sync
      ? {
          label: 'Last sync',
          tone: contentSyncStale(data.content_sync.synced_at) ? 'warn' : undefined,
          value: data.content_sync.synced_at ? (
            <Timestamp value={data.content_sync.synced_at} />
          ) : (
            'Not synced yet'
          ),
        }
      : {
          label: 'Last run',
          value: (
            <>
              <StatusMark {...runTone(shownLast)} />
              {shownLast && triggerText((shownLast as Record<string, unknown>).trigger)
                ? ` · ${triggerText((shownLast as Record<string, unknown>).trigger)}`
                : ''}
              {shownLast && (
                <>
                  {' · '}
                  <Timestamp value={String(shownLast.started_at ?? '')} />
                </>
              )}
            </>
          ),
        },
    ...(spent !== null
      ? [
          {
            label: 'Spent',
            value: `${formatUsd(spent)}${
              spentByStage(data).length > 1
                ? ` (${spentByStage(data)
                    .map((e) => `${e.stage} ${formatUsd(e.usd)}`)
                    .join(', ')})`
                : ''
            }`,
          },
        ]
      : []),
    ...(data.content_sync
      ? []
      : [
          {
            label: 'Next run',
            value: data.next_run_at ? <Timestamp value={data.next_run_at} /> : 'Not scheduled',
          },
        ]),
  ]
  const rows = notIndexedRows(data)
  const factsBusy = claimExtractionBusy(data)
  const olderVersion = data.facts_older_version_documents ?? 0
  const factsNotes: NoteItem[] = factsLines(data)
    .filter((line) => line.warn)
    .map((line) => ({
      id: line.text,
      tone: 'warn',
      title: line.text,
      ...(line.settings
        ? { action: { label: 'Open Instance settings', href: '/admin/server-config' } }
        : {}),
    }))
  if (olderVersion > 0) {
    factsNotes.push({
      id: 'older-version',
      tone: 'neutral',
      title: `${formatNumber(olderVersion)} ${pluralWord(olderVersion, 'document')} extracted under an older model, prompt or ontology`,
      detail: factsBusy
        ? 'They change only when you start a re-read. You can start one once the current pass finishes.'
        : 'They change only when you start a re-read.',
      ...(factsBusy || busy
        ? {}
        : { action: { label: 'Re-read documents', onClick: previewReread } }),
    })
  }

  return (
    <>
      <SidePanelSection title="Indexing" description={live ?? undefined} end={<>{head}</>}>
        {status.isError && (
          <Note
            tone="warn"
            heading="Couldn’t refresh"
            actions={[{ label: 'Retry', onClick: () => void status.refetch() }]}
          >
            Showing the last read{data.as_of ? ' from ' : ''}
            {data.as_of && <Timestamp value={data.as_of} />}.
          </Note>
        )}
        <FactList facts={indexingFacts} layout="properties" label="Indexing" />
        {running && <RunningDetail run={running} canStop={data.can_stop} />}
      </SidePanelSection>

      <SidePanelSection
        title="Not indexed"
        description={
          rows.length === 0 ? 'Nothing not indexed — every attempted file is indexed.' : undefined
        }
      >
        {rows.length > 0 && (
          <FactList
            layout="properties"
            label="Not indexed"
            facts={rows.map((row) => ({
              label: row.label,
              value: row.action ? (
                <>
                  {formatNumber(row.count)} ·{' '}
                  <ButtonInline
                    disabled={busy || crawlBusy}
                    onClick={() => row.action && retry(row.action.kind)}
                  >
                    {row.action.label}
                  </ButtonInline>
                </>
              ) : (
                formatNumber(row.count)
              ),
            }))}
          />
        )}
      </SidePanelSection>

      <SidePanelSection
        title="Claim extraction"
        description={factsLines(data)
          .filter((line) => !line.warn)
          .map((line) => line.text)
          .concat(
            running && isFactsPhase(running) ? ['Extracting claims in the current crawl'] : [],
          )
          .join(' · ')}
        end={
          <Tooltip
            tooltip={factsReady ? 'Extract claims from the documents indexed so far' : undefined}
            triggerAsChild
          >
            <Button
              type="button"
              variant="secondary"
              size="small"
              disabled={factsBusy || busy}
              disabledReason={
                factsReady ? undefined : factsUnreadyText(fs?.facts_extraction_unready_switch)
              }
              onClick={runFacts}
            >
              Run claim extraction
            </Button>
          </Tooltip>
        }
      >
        {factsNotes.length > 0 && <Note items={byUrgency(factsNotes)} />}
        <RejectedClaims lastRun={source.file_source?.last_run ?? null} />
        {facts.data ? (
          <FactList
            layout="properties"
            label="Knowledge graph"
            facts={[
              {
                label: 'Nodes',
                value: facts.data.facts == null ? '—' : formatNumber(facts.data.facts),
              },
              {
                label: 'Edges',
                value: facts.data.edges == null ? '—' : formatNumber(facts.data.edges),
              },
            ]}
          />
        ) : (
          <StateView
            state={facts.isError ? 'failed' : 'loading'}
            message={
              facts.isError
                ? `Couldn't load the knowledge graph counts: ${message(facts.error, 'unknown error')}`
                : 'Loading the knowledge graph counts…'
            }
          />
        )}
      </SidePanelSection>

      <SidePanelSection
        title={data.content_sync ? 'Crawls' : `Crawls (${data.runs_total})`}
        end={
          <>
            <Button
              type="button"
              variant="secondary"
              size="small"
              onClick={() => setCompletenessOpen(true)}
            >
              Completeness
            </Button>
          </>
        }
      >
        <RunHistory client={client} connectionId={id} recentOnly={data.content_sync !== null} />
      </SidePanelSection>

      <DialogShell
        open={runNowOpen}
        title="Run now"
        onDismiss={() => {
          setRunNowOpen(false)
          setFormError(null)
        }}
        error={formError ?? undefined}
        actions={
          <>
            <Button
              type="button"
              variant="invisible"
              onClick={() => {
                setRunNowOpen(false)
                setFormError(null)
              }}
            >
              Cancel
            </Button>
            <Button type="button" variant="primary" disabled={busy} onClick={startRun}>
              {busy ? 'Starting…' : 'Start'}
            </Button>
          </>
        }
      >
        <p>
          {documentMode
            ? `${RUN_NOW_DOCUMENT_MODE} Documents already indexed are not touched.`
            : 'Index what changed since the last crawl. Documents already indexed are not touched.'}
        </p>
        {RUN_OPTIONS.map((option) => (
          <FormGroup key={option.key}>
            <Checkbox
              id={`sp-run-${option.key}`}
              checked={form[option.key] === true}
              onCheckedChange={(on) => setForm({ ...form, [option.key]: on === true })}
            >
              {option.label(data)}
            </Checkbox>
          </FormGroup>
        ))}
        <ButtonInline onClick={() => setShardsOpen(true)}>
          Preview how this site will be split
        </ButtonInline>
        <Collapsible>
          <Collapsible.Trigger asChild>
            <ButtonInline>Advanced</ButtonInline>
          </Collapsible.Trigger>
          <Collapsible.Content className="tw:flex tw:flex-col tw:gap-3 tw:pt-3">
            <FormGroup>
              <Label htmlFor="sp-run-concurrency">Documents in parallel</Label>
              <TextInput
                id="sp-run-concurrency"
                inputMode="numeric"
                value={form.concurrency}
                onValueChange={(concurrency) => setForm({ ...form, concurrency })}
                placeholder="1–16"
              />
            </FormGroup>
            <FormGroup>
              <Label htmlFor="sp-run-timeout">Time limit (s)</Label>
              <TextInput
                id="sp-run-timeout"
                inputMode="numeric"
                value={form.timeout_s}
                onValueChange={(timeout_s) => setForm({ ...form, timeout_s })}
                placeholder="0–86400"
              />
            </FormGroup>
          </Collapsible.Content>
        </Collapsible>
      </DialogShell>

      <ConfirmAction
        open={confirm === 'stop'}
        title="Stop this crawl?"
        body="What it has already ingested is kept — the next run can resume."
        confirmLabel="Stop"
        busyLabel="Stopping…"
        busy={busy}
        error={confirmError ?? undefined}
        onCancel={() => {
          setConfirm(null)
          setConfirmError(null)
        }}
        onConfirm={stopNow}
      />
      <ConfirmAction
        open={confirm === 'cancel'}
        title="Cancel this crawl?"
        body="This force-closes it even if the worker never reacts — what it already ingested is kept, but the crawl itself will not finish on its own. Use this only after Stop hasn’t worked."
        confirmLabel="Cancel run"
        busyLabel="Cancelling…"
        busy={busy}
        error={confirmError ?? undefined}
        onCancel={() => {
          setConfirm(null)
          setConfirmError(null)
        }}
        onConfirm={cancelNow}
      />
      <ConfirmAction
        open={reread !== null}
        title={`Re-read ${formatNumber(reread?.documents ?? 0)} ${pluralWord(reread?.documents ?? 0, 'document')}?`}
        body={
          reread?.estimatedCostUsd !== null && reread?.estimatedCostUsd !== undefined
            ? `Each one goes to the model again, about ${formatUsd(reread.estimatedCostUsd)} in total, estimated from this instance's recent extraction costs.`
            : 'Each one goes to the model again. There is no cost history on this instance yet, so no estimate is available.'
        }
        confirmLabel="Re-read"
        busyLabel="Starting…"
        tone="primary"
        busy={busy}
        error={confirmError ?? undefined}
        onCancel={() => {
          setReread(null)
          setConfirmError(null)
        }}
        onConfirm={startReread}
      />
      {shardsOpen && (
        <ShardPreviewDialog
          client={client}
          connectionId={id}
          onClose={() => setShardsOpen(false)}
        />
      )}
      <CompletenessPanel
        api={api}
        row={
          completenessOpen ? { connection_id: id, connection_name: source.name, run: null } : null
        }
        onClose={() => setCompletenessOpen(false)}
      />
    </>
  )
}

const RECENT_CRAWL_DAYS = 7

function RunHistory({
  client,
  connectionId,
  recentOnly,
}: {
  client: AdminDataSourcesClient
  connectionId: string
  recentOnly: boolean
}) {
  const runs = useQuery({
    queryKey: ['admin-data-sources', 'sp-runs', connectionId],
    queryFn: () => client.spRuns(connectionId),
    retry: false,
  })
  if (!runs.data)
    return (
      <StateView
        state={runs.isError ? 'failed' : 'loading'}
        message={
          runs.isError
            ? isPgOnly(runs.error)
              ? 'Run history needs a Postgres backend.'
              : `Failed to load the crawls: ${message(runs.error, 'unknown error')}`
            : 'Loading runs…'
        }
      />
    )
  const since = Date.now() - RECENT_CRAWL_DAYS * 24 * 60 * 60 * 1000
  const shown = recentOnly
    ? runs.data.runs.filter((run) => run.started_at && Date.parse(String(run.started_at)) >= since)
    : runs.data.runs
  if (shown.length === 0)
    return (
      <StateView
        state="empty"
        message={
          recentOnly
            ? `No crawls in the last ${RECENT_CRAWL_DAYS} days. Run now starts one.`
            : 'No crawls yet — Run now starts the first one.'
        }
      />
    )
  const older = recentOnly ? 0 : runs.data.total - runs.data.runs.length
  return (
    <>
      <CollapsibleList
        label="Runs"
        initialCount={10}
        items={shown.map((run, index) => ({
          id: String(run.id ?? index),
          summary: <RunHead run={run} />,
          detail: hasRunDetail(run) ? (
            <RunErrors client={client} connectionId={connectionId} run={run} />
          ) : undefined,
        }))}
      />
      {older > 0 && <p>{older} older crawls not shown.</p>}
    </>
  )
}

function hasRunDetail(run: SpRun): boolean {
  const r = run as SpRun & Record<string, unknown>
  const positive = (v: unknown) => typeof v === 'number' && v > 0
  return (
    positive(r.errors) ||
    Boolean(r.error) ||
    positive(r.skipped_unsupported) ||
    positive(r.skipped_doomed)
  )
}

function RunHead({ run }: { run: SpRun }) {
  const summary = runSummary(run)
  return (
    <>
      <StatusMark {...runTone(run)} quiet />
      {run.started_at
        ? ` · ${momentText(String(run.started_at), new Date(), { withDay: true })}`
        : ''}
      {summary ? ` · ${summary}` : ''}
    </>
  )
}

function RunErrors({
  client,
  connectionId,
  run,
}: {
  client: AdminDataSourcesClient
  connectionId: string
  run: SpRun
}) {
  const runId = typeof run.id === 'string' ? run.id : ''
  const detail = useQuery({
    queryKey: ['admin-data-sources', 'sp-run', connectionId, runId],
    queryFn: () => client.spRunDetail(connectionId, runId),
    enabled: runId !== '',
    retry: false,
  })
  if (!detail.data)
    return (
      <StateView
        state={detail.isError ? 'failed' : 'loading'}
        message={
          detail.isError
            ? `Couldn't load the per-file detail — ${message(detail.error, 'unknown error')}`
            : 'Loading the per-file detail…'
        }
      />
    )
  const report = (detail.data.report ?? {}) as {
    errors_detail?: {
      items?: {
        path?: string | null
        reason?: string
        status_code?: number | null
        detail?: string
      }[]
      total?: number
      truncated?: boolean
    }
  }
  const items = report.errors_detail?.items ?? []
  const groups = runItemGroups(detail.data.report)
  if (!run.error && items.length === 0 && groups.length === 0)
    return <StateView state="empty" message="No per-document detail was recorded for this crawl." />
  return (
    <>
      {run.error && <p>{run.error}</p>}
      {items.length > 0 && (
        <FactList
          layout="properties"
          label="Errors"
          facts={items.map((item, i) => ({
            key: `${i}`,
            label: item.path ?? '(redacted)',
            value: [item.reason, item.status_code ? `HTTP ${item.status_code}` : '', item.detail]
              .filter(Boolean)
              .join(' · '),
          }))}
        />
      )}
      {report.errors_detail?.truncated && (
        <p>
          Showing {items.length} of {report.errors_detail.total ?? items.length} errors.
        </p>
      )}
      {groups.map((group) => (
        <Fragment key={group.key}>
          <p>
            <strong>{group.heading}</strong>
          </p>
          <FactList
            layout="properties"
            label={group.heading}
            facts={group.items.map((item, i) => ({
              key: `${group.key}-${i}`,
              label: item.path,
              value: item.reason,
            }))}
          />
          {group.truncated && <p>List truncated — not every document is shown.</p>}
        </Fragment>
      ))}
    </>
  )
}

function RunningDetail({ run, canStop }: { run: SpRun; canStop: boolean }) {
  const diag = runDiagnostics(run)
  const shards = shardRows(run)
  const now: Fact[] = []
  if (diag.phase || diag.current)
    now.push({
      label: 'Now',
      value: [diag.phase, diag.current].filter(Boolean).join(' · '),
    })
  if (diag.recent.length)
    now.push({
      label: 'Recent',
      value: diag.recent.map((r) => `${r.path}${r.outcome ? ` (${r.outcome})` : ''}`).join(', '),
    })
  return (
    <>
      {diag.warnings.map((w) => (
        <Note key={w} tone="warn">
          {w}
        </Note>
      ))}
      {now.length > 0 && <FactList facts={now} layout="properties" label="Current activity" />}
      {shards.length > 0 && (
        <FactList
          layout="properties"
          label="Shards"
          facts={shards.map((s) => ({
            key: s.key,
            label: s.label,
            value: s.text,
            tone: s.warn ? 'warn' : undefined,
          }))}
        />
      )}
      {!canStop && (
        <p>A running crawl cannot be stopped from here yet — it finishes, or the worker ends it.</p>
      )}
    </>
  )
}

type LastRun = NonNullable<NonNullable<DataSource['file_source']>['last_run']>

function RejectedClaims({ lastRun }: { lastRun: LastRun | null }) {
  const [open, setOpen] = useState<RejectionCategory | null>(null)
  if (!lastRun)
    return (
      <FactList
        layout="properties"
        label="Rejected claims"
        facts={[{ label: 'Rejected claims (last pass)', value: 'No claim extraction pass yet' }]}
      />
    )
  const groups = open ? rejectionGroups(lastRun[open]) : []
  const title = REJECTION_CATEGORIES.find(([key]) => key === open)?.[1] ?? ''
  return (
    <>
      <FactList
        layout="properties"
        label="Rejected claims (last pass)"
        facts={REJECTION_CATEGORIES.map(([key, label]) => {
          const n = lastRun[key].length
          return {
            key,
            label,
            tone: n > 0 && key !== 'deferred' ? ('warn' as const) : undefined,
            value:
              n > 0 ? (
                <>
                  {formatNumber(n)} · <ButtonInline onClick={() => setOpen(key)}>View</ButtonInline>
                </>
              ) : (
                '0'
              ),
          }
        })}
      />
      {open && (
        <DialogShell
          open
          size="large"
          title={`${title} — last pass`}
          onDismiss={() => setOpen(null)}
          actions={
            <Button type="button" variant="invisible" onClick={() => setOpen(null)}>
              Close
            </Button>
          }
        >
          {groups.length ? (
            <FactList
              layout="properties"
              label={title}
              facts={groups.map((g) => ({
                key: g.key,
                label: g.count > 1 ? `${g.document} (${g.count}×)` : g.document,
                value: g.reason,
              }))}
            />
          ) : (
            <StateView state="empty" message="Nothing in this category in the last pass." />
          )}
        </DialogShell>
      )}
    </>
  )
}

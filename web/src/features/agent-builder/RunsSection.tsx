import { Button } from '@keboola/design'
import { useQuery, useQueryClient, type InfiniteData } from '@tanstack/react-query'
import { useState } from 'react'
import { ApiError } from '../../api/errors'
import {
  AppLink,
  ConfirmAction,
  FactList,
  LoadMore,
  Note,
  StateView,
  StatusMark,
} from '../../patterns'
import { BuilderItem, BuilderSection } from '../../patterns/BuilderShell'
import { runStatus } from '../../patterns/statusWords'
import { formatTimestamp } from '../../patterns/timeFormat'
import {
  CANCEL_NOTE,
  CANCEL_PENDING_NOTE,
  cancelHeadline,
  errorCode,
  externalOutcome,
  formatCost,
  formatDuration,
  loadFailure,
  loadFailureSummary,
  mutationError,
  paymentsLine,
  runsSummary,
  type CancelOutcome,
  type Run,
  type RunPage,
} from '../agent-settings/autonomyModel'
import { reviewFacts, reviewNote } from '../agents-list/review'
import { SectionLoadFailure, type SectionChrome } from './SectionLoadFailure'
import { autonomyKey, type Autonomy } from '../agent-settings/useAutonomy'
import { TEXT_LINK } from '../../patterns/textLink'

interface CancelState {
  busy?: boolean
  error?: string
  result?: CancelOutcome
}

function RunDetailView({ autonomy, run }: { autonomy: Autonomy; run: Run }) {
  const detail = useQuery({
    queryKey: autonomyKey(autonomy.target?.id ?? '', `run:${run.id}`),
    queryFn: () => autonomy.client.run(autonomy.target?.slug ?? '', run.id),
    retry: false,
  })
  if (detail.isPending) return <StateView state="loading" message="Loading the run…" />
  if (!detail.data)
    return (
      <Note tone="danger" role="alert">
        Could not load this run.
      </Note>
    )
  const outcome = externalOutcome(detail.data)
  return (
    <>
      <p className="tw:m-0 tw:flex tw:flex-wrap tw:items-center tw:gap-1.5 tw:text-sm">
        <strong>Outcome</strong>{' '}
        {outcome ? (
          <>
            <StatusMark
              tone={outcome.result === 'success' ? 'ready' : 'failed'}
              label={`${outcome.kind} · ${outcome.result}`}
            />
            {outcome.url && (
              <AppLink href={outcome.url} external className={TEXT_LINK}>
                {outcome.url}
              </AppLink>
            )}
            {outcome.recorded_at && (
              <span className="tw:text-muted-foreground">
                recorded {formatTimestamp(outcome.recorded_at)}
              </span>
            )}
          </>
        ) : (
          <span className="tw:text-muted-foreground">None reported</span>
        )}
      </p>
      {detail.data.review ? (
        <FactList
          layout="columns"
          label="Review of its answer"
          facts={reviewFacts(
            detail.data.review,
            detail.data.review.duration_ms ? formatDuration(detail.data.review.duration_ms) : null,
          )}
        />
      ) : null}
      {detail.data.prompt && (
        <>
          <strong className="tw:text-sm">Prompt</strong>
          <p className="tw:m-0 tw:whitespace-pre-wrap tw:text-sm">{detail.data.prompt}</p>
        </>
      )}
    </>
  )
}

function RunRow({
  autonomy,
  run,
  cancel,
  onCancel,
  onUpdate,
}: {
  autonomy: Autonomy
  run: Run
  cancel: CancelState
  onCancel: () => void
  onUpdate: (next: Run) => void
}) {
  const queryClient = useQueryClient()
  const [open, setOpen] = useState(false)
  const [dismiss, setDismiss] = useState<'idle' | 'busy' | 'failed'>('idle')
  const status = runStatus(run.status, run.report_kind, run.end_reason)
  const meta = [
    run.trigger_kind,
    run.started_at ? formatTimestamp(run.started_at) : '',
    run.duration_ms != null ? formatDuration(run.duration_ms) : '',
    run.cost_usd != null ? formatCost(run.cost_usd) : '',
    run.review ? reviewNote(run.review) : '',
  ]
    .filter(Boolean)
    .join(' · ')
  const doDismiss = () => {
    setDismiss('busy')
    autonomy.client
      .acknowledge(autonomy.target?.slug ?? '', run.id)
      .then((updated) => {
        onUpdate(updated)
        setDismiss('idle')
        void queryClient.invalidateQueries({ queryKey: ['agents-index'] })
      })
      .catch(() => setDismiss('failed'))
  }
  return (
    <BuilderItem
      title={
        <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
          <StatusMark tone={status.tone} label={status.label} />
          {run.asks_owner && status.tone !== 'needs-you' && (
            <span title={run.attention_reason || 'Needs your attention'}>
              <StatusMark tone="needs-you" />
            </span>
          )}
          {run.cancel_status === 'stopped' && run.status !== 'cancelled' && (
            <span title="A stop was requested and confirmed.">
              <StatusMark tone="stopped" />
            </span>
          )}
          {run.cancel_status === 'requested' && (
            <span title={CANCEL_PENDING_NOTE}>
              <StatusMark tone="draft" label="Stop requested" />
            </span>
          )}
        </span>
      }
      actions={
        <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
          {!run.asks_owner && run.cleared_by === 'later_success' && (
            <span
              className="tw:text-sm tw:text-muted-foreground"
              title="A later run of this schedule succeeded, so this one stopped asking for attention."
            >
              Cleared by a later run
            </span>
          )}
          {run.asks_owner && (
            <Button
              variant="secondary"
              size="small"
              disabled={dismiss === 'busy'}
              title="Stop this run asking for attention. It keeps its status."
              onClick={doDismiss}
            >
              {dismiss === 'failed' ? 'Couldn’t dismiss — try again' : 'Dismiss'}
            </Button>
          )}
          {run.can_cancel && (
            <Button
              variant="secondary"
              size="small"
              disabled={cancel.busy}
              title={CANCEL_NOTE}
              onClick={onCancel}
            >
              {cancel.busy ? 'Stopping…' : 'Cancel run'}
            </Button>
          )}
          {run.session_id && (
            <Button variant="secondary" size="small" asChild>
              <AppLink href={`/chat?session=${encodeURIComponent(run.session_id)}`}>
                Transcript
              </AppLink>
            </Button>
          )}
          <Button
            variant="secondary"
            size="small"
            aria-expanded={open}
            onClick={() => setOpen((was) => !was)}
          >
            {open ? 'Hide' : 'Details'}
          </Button>
        </span>
      }
    >
      {run.summary && (
        <p className="tw:m-0 tw:text-sm" title={run.summary}>
          {run.summary}
        </p>
      )}
      {run.error_message && (
        <p className="tw:m-0 tw:text-sm tw:text-destructive">
          {run.error_code ? `${run.error_code}: ` : ''}
          {run.error_message}
        </p>
      )}
      {!run.summary && !run.error_message && run.attention_reason && (
        <p className="tw:m-0 tw:text-sm">{run.attention_reason}</p>
      )}
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">{meta}</p>
      {cancel.error && (
        <Note tone="danger" role="alert">
          {cancel.error}
        </Note>
      )}
      {cancel.result && (
        <Note tone="neutral">
          {cancelHeadline(cancel.result)}
          {paymentsLine(cancel.result) && (
            <span className="tw:block tw:text-muted-foreground">{paymentsLine(cancel.result)}</span>
          )}
        </Note>
      )}
      {open && <RunDetailView autonomy={autonomy} run={run} />}
    </BuilderItem>
  )
}

export function RunsSection({ chrome, autonomy }: { chrome: SectionChrome; autonomy: Autonomy }) {
  const queryClient = useQueryClient()
  const key = autonomyKey(autonomy.target?.id ?? '', 'runs')
  const runs = autonomy.runs
  const rows = runs.data?.pages.flatMap((page) => page.data)
  const hasMore = runs.hasNextPage
  const failure = runs.error && !runs.data ? loadFailure(runs.error) : null
  const [cancels, setCancels] = useState<Record<string, CancelState>>({})
  const [asking, setAsking] = useState<Run | null>(null)

  const patch = (id: string, change: (run: Run) => Run) =>
    queryClient.setQueryData<InfiniteData<RunPage, string | null>>(key, (data) =>
      data
        ? {
            ...data,
            pages: data.pages.map((page) => ({
              ...page,
              data: page.data.map((run) => (run.id === id ? change(run) : run)),
            })),
          }
        : data,
    )

  const refresh = () => {
    setCancels({})
    void queryClient.resetQueries({ queryKey: key })
  }

  const cancel = () => {
    const run = asking
    if (!run) return
    setAsking(null)
    setCancels((was) => ({ ...was, [run.id]: { busy: true } }))
    autonomy.client
      .cancel(run.id)
      .then((result) => {
        setCancels((was) => ({ ...was, [run.id]: { result } }))
        patch(run.id, (row) => ({
          ...row,
          can_cancel: false,
          cancel_status: result.state === 'requested' ? 'requested' : 'stopped',
          status: result.run.status || row.status,
        }))
      })
      .catch((failure: unknown) => {
        if (
          failure instanceof ApiError &&
          failure.status === 409 &&
          errorCode(failure) === 'run_already_finished'
        ) {
          setCancels((was) => ({ ...was, [run.id]: { result: { state: 'finished' } } }))
          patch(run.id, (row) => ({ ...row, can_cancel: false }))
          return
        }
        setCancels((was) => ({
          ...was,
          [run.id]: { error: mutationError(failure, 'Could not request the stop — try again.') },
        }))
      })
  }

  return (
    <BuilderSection
      {...chrome}
      title="Runs"
      note="what it did"
      summary={failure ? loadFailureSummary(failure) : runsSummary(rows, hasMore)}
    >
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        Every run of this agent, whatever started it — newest first.
      </p>
      {failure ? (
        <SectionLoadFailure kind={failure} what="Runs" />
      ) : !rows ? (
        <StateView state="loading" message="Loading runs…" />
      ) : (
        <>
          <span>
            <Button variant="secondary" size="small" onClick={refresh}>
              Refresh
            </Button>
          </span>
          {rows.length ? (
            rows.map((run) => (
              <RunRow
                key={run.id}
                autonomy={autonomy}
                run={run}
                cancel={cancels[run.id] ?? {}}
                onCancel={() => setAsking(run)}
                onUpdate={(next) => patch(run.id, () => next)}
              />
            ))
          ) : (
            <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
              No runs yet. Schedules, triggers, the agent API and chat all land here.
            </p>
          )}
          {runs.isFetchNextPageError && (
            <p className="tw:m-0 tw:text-sm" role="alert">
              Could not load older runs. Try again.
            </p>
          )}
          <LoadMore
            hasMore={hasMore}
            busy={runs.isFetchingNextPage}
            label="Show older runs"
            onLoad={() => void runs.fetchNextPage()}
          />
        </>
      )}
      <ConfirmAction
        open={!!asking}
        title="Request a stop of this run?"
        body={CANCEL_NOTE}
        confirmLabel="Request stop"
        busy={false}
        onCancel={() => setAsking(null)}
        onConfirm={cancel}
      />
    </BuilderSection>
  )
}

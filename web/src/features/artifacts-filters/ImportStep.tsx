import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import {
  AppLink,
  ChoiceList,
  FactList,
  FactStrip,
  Note,
  StateView,
  StatusMark,
  formatBytes,
  formatNumber,
  runStatus,
  type ChoiceListItem,
  type Fact,
} from '../../patterns'
import { FailedState } from './FailedState'
import { VerificationView } from './VerificationView'
import {
  ARTIFACT_ERRORS,
  KNOWLEDGE_IMPORT_REPORT_KEY,
  KNOWLEDGE_IMPORT_RUNS_KEY,
  RUN_ERRORS,
  SKIP_REASONS,
  importErrorMessage,
  isRunActive,
  type ImportRun,
  type KnowledgeImportRow,
  type ReportSpace,
  type knowledgeImportApi,
} from './knowledgeImportApi'

type Api = ReturnType<typeof knowledgeImportApi>

export const RUNS_POLL_MS = 3000
const MAX_SKIPPED_SHOWN = 50
const INDENT = '\u2003'
export const SPACE_ACCESS_NOTE =
  'A Space only groups artifacts for reading. It does not share what is inside it: only you can see the Space and everything in it, and sharing is a later step.'

export function useImportRuns(api: Api, open: KnowledgeImportRow | undefined, enabled: boolean) {
  const id = open?.id
  const ready = enabled && id !== undefined && open?.state === 'inventory_done'
  return useQuery({
    queryKey: [...KNOWLEDGE_IMPORT_RUNS_KEY, id],
    queryFn: () => api.listRuns(id as string),
    enabled: ready,
    refetchInterval: (query) => (query.state.data?.runs.some(isRunActive) ? RUNS_POLL_MS : false),
  })
}

export function runMark(run: Pick<ImportRun, 'state' | 'error'>) {
  if (run.state === 'queued') return runStatus('queued')
  if (run.state === 'running') return runStatus('running')
  if (run.state === 'done') return runStatus('completed', null)
  if (run.state === 'cancelled') return runStatus('cancelled')
  return runStatus('failed')
}

export function progressLine(run: ImportRun): string {
  const progress = run.progress
  const total = progress?.total ?? 0
  if (run.mode === 'preview') return 'Reading the Space to check the plan…'
  if (run.mode === 'verify') return 'Checking the imported Space against Confluence…'
  if (run.phase === 'reconcile') return 'Building the Spaces…'
  if (run.phase === 'planning' || total === 0) return 'Reading the Space…'
  const position = Math.min((progress?.completed ?? 0) + 1, total)
  return `Importing artifact ${formatNumber(position)} of ${formatNumber(total)}`
}

export function errorText(error: string | null): string | null {
  if (!error) return null
  return RUN_ERRORS[error] ?? 'The Space import stopped on an error.'
}

export function artifactError(error: string | null): string {
  if (!error) return 'Failed'
  const key = error.split(':')[0] ?? error
  return ARTIFACT_ERRORS[error] ?? ARTIFACT_ERRORS[key] ?? error
}

function spaceItems(spaces: ReportSpace[]): ChoiceListItem<string>[] {
  return spaces
    .filter((space) => space.type !== 'personal')
    .map((space) => ({
      value: space.id,
      title: space.name ?? space.key ?? space.id,
      description: [
        space.key,
        `${formatNumber(space.pages + space.archived_pages)} pages`,
        `${formatNumber(space.attachments)} files, ${formatBytes(space.attachment_bytes)}`,
      ]
        .filter(Boolean)
        .join(' · '),
      searchText: `${space.name ?? ''} ${space.key ?? ''}`,
    }))
}

function skippedFacts(run: ImportRun): Fact[] {
  const skipped = run.result?.skipped ?? []
  return skipped.slice(0, MAX_SKIPPED_SHOWN).map((item) => ({
    key: item.id,
    label: item.title || `Page or folder ${item.id}`,
    value:
      (SKIP_REASONS[item.reason] ?? item.reason) +
      (item.descendants > 0 ? `, with ${formatNumber(item.descendants)} pages under it` : ''),
  }))
}

export function planFacts(run: ImportRun): Fact[] {
  return (run.result?.summary?.tree ?? []).map((entry) => ({
    key: entry.key,
    label: `${INDENT.repeat(Math.max(entry.depth - 1, 0))}${entry.title}`,
    value: `${formatNumber(entry.pages)} pages, ${formatNumber(entry.artifacts)} artifacts, ${formatNumber(entry.spaces)} nested Spaces`,
  }))
}

function PlanView({
  run,
  busy,
  startError,
  onConfirm,
  onCheckAgain,
  onBack,
}: {
  run: ImportRun
  busy: boolean
  startError: unknown
  onConfirm: () => void
  onCheckAgain: () => void
  onBack: () => void
}) {
  const summary = run.result?.summary
  const skipped = skippedFacts(run)
  const skippedTotal = run.result?.skipped_total ?? 0
  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      <Note tone="neutral" heading={`Plan for ${run.result?.space?.name ?? 'this Space'}`}>
        Nothing is imported yet. Check what will be created, then confirm. {SPACE_ACCESS_NOTE}
      </Note>
      <FactStrip
        label="What will be created"
        facts={[
          { label: 'Spaces', value: formatNumber(summary?.spaces ?? 0) },
          { label: 'Artifacts', value: formatNumber(summary?.artifacts ?? 0) },
          { label: 'Pages', value: formatNumber(summary?.pages ?? 0) },
          { label: 'Left out', value: formatNumber(summary?.skipped ?? 0) },
        ]}
      />
      <FactList label="Spaces and their sizes" facts={planFacts(run)} />
      {skipped.length > 0 && (
        <FactList label={`Left out (${formatNumber(skippedTotal)})`} facts={skipped} />
      )}
      {startError !== null && startError !== undefined && (
        <FailedState message={importErrorMessage(startError)} onRetry={onConfirm} />
      )}
      <div className="tw:flex tw:gap-2">
        <Button
          type="button"
          variant="primary"
          disabledReason={busy ? 'The import is starting.' : undefined}
          onClick={onConfirm}
        >
          {busy ? 'Starting…' : 'Confirm and start the import'}
        </Button>
        <Button
          type="button"
          variant="secondary"
          disabledReason={busy ? 'The import is starting.' : undefined}
          onClick={onCheckAgain}
        >
          Check the plan again
        </Button>
        <Button
          type="button"
          variant="secondary"
          disabledReason={busy ? 'The import is starting.' : undefined}
          onClick={onBack}
        >
          Choose another Space
        </Button>
      </div>
    </div>
  )
}

function ProgressView({
  run,
  cancel,
  cancelling,
}: {
  run: ImportRun
  cancel: () => void
  cancelling: boolean
}) {
  const progress = run.progress
  const status = runMark(run)
  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      {status && <StatusMark tone={status.tone} label={status.label} size="md" />}
      <p>{progressLine(run)}</p>
      {progress?.detail && <Note tone="neutral">{progress.detail}</Note>}
      {progress?.current?.title && run.phase === 'importing' && (
        <Note tone="neutral">Working on: {progress.current.title}</Note>
      )}
      {run.mode === 'import' && (
        <FactStrip
          label="So far"
          facts={[
            { label: 'Imported', value: formatNumber(progress?.completed ?? 0) },
            { label: 'Failed', value: formatNumber(progress?.failed ?? 0) },
            { label: 'Requests', value: formatNumber(progress?.requests ?? 0) },
          ]}
        />
      )}
      <div>
        <Button
          type="button"
          variant="secondary"
          disabledReason={
            cancelling || run.cancel_requested ? 'The import is stopping.' : undefined
          }
          onClick={cancel}
        >
          {cancelling || run.cancel_requested
            ? 'Stopping…'
            : run.mode === 'preview' || run.mode === 'verify'
              ? 'Stop checking'
              : 'Stop the import'}
        </Button>
      </div>
    </div>
  )
}

function ResultView({ run }: { run: ImportRun }) {
  const status = runMark(run)
  const message = errorText(run.error)
  const imported = run.artifacts.filter((a) => a.state === 'done' && a.artifact_id)
  const failed = run.artifacts.filter((a) => a.state === 'failed')
  const waiting = run.artifacts.filter((a) => !['done', 'failed'].includes(a.state))
  const gaps = run.progress?.gaps ?? []
  const partial = run.artifacts.filter(
    (a) => a.state === 'done' && ((a.notes?.partial as string[] | undefined) ?? []).length > 0,
  )
  const linksLeft = run.artifacts.reduce(
    (total, a) => total + (typeof a.notes?.links_left === 'number' ? a.notes.links_left : 0),
    0,
  )
  const skipped = skippedFacts(run)
  const skippedTotal = run.result?.skipped_total ?? 0
  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      {status && <StatusMark tone={status.tone} label={status.label} size="md" />}
      {message && run.state !== 'done' && <Note tone="warn">{message}</Note>}
      {run.state === 'done' && run.result?.top_space && (
        <Note tone="neutral" heading="The imported Space">
          <AppLink href={`/artifacts/${encodeURIComponent(run.result.top_space.artifact_id)}`}>
            Open {run.result.top_space.title}
          </AppLink>
          . {SPACE_ACCESS_NOTE}
        </Note>
      )}
      {gaps.length > 0 && (
        <Note tone="warn" heading="Imported with gaps">
          {gaps.join('; ')}.
        </Note>
      )}
      {partial.length > 0 && (
        <FactList
          label={`Imported partly (${formatNumber(partial.length)})`}
          facts={partial.map((a) => ({
            key: a.id,
            label: a.title,
            value: ((a.notes?.partial as string[] | undefined) ?? []).join(', '),
            tone: 'warn' as const,
          }))}
        />
      )}
      {Object.keys(run.result?.incomplete ?? {}).length > 0 && (
        <FactList
          label="Not fully read"
          facts={Object.entries(run.result?.incomplete ?? {}).map(([id, reason]) => ({
            key: id,
            label: `Page or folder ${id}`,
            value: reason,
          }))}
        />
      )}
      {linksLeft > 0 && (
        <Note tone="neutral">
          {formatNumber(linksLeft)} short Confluence links could not be matched to a page and still
          open Confluence.
        </Note>
      )}
      {(run.result?.notes ?? []).map((note) => (
        <Note key={note} tone="neutral">
          {note}
        </Note>
      ))}
      {imported.length > 0 && (
        <FactList
          label={`Imported (${formatNumber(imported.length)})`}
          facts={imported.map((a) => ({
            key: a.id,
            label: a.role === 'space' ? `${a.title} (Space)` : a.title,
            value: (
              <AppLink href={`/artifacts/${encodeURIComponent(a.artifact_id as string)}`}>
                Open
              </AppLink>
            ),
          }))}
        />
      )}
      {failed.length > 0 && (
        <FactList
          label={`Failed (${formatNumber(failed.length)})`}
          facts={failed.map((a) => ({
            key: a.id,
            label: a.title,
            value: artifactError(a.error),
            tone: 'danger' as const,
          }))}
        />
      )}
      {waiting.length > 0 && (
        <Note tone="neutral">
          {formatNumber(waiting.length)} artifacts were not reached. Run the import again to
          continue.
        </Note>
      )}
      {skipped.length > 0 && (
        <FactList label={`Left out (${formatNumber(skippedTotal)})`} facts={skipped} />
      )}
      {skippedTotal > skipped.length && (
        <Note tone="neutral">
          {formatNumber(skippedTotal - skipped.length)} more were left out for the same kinds of
          reasons.
        </Note>
      )}
      {run.result?.strip_macros && (
        <Note tone="neutral">
          Because some pages were left out, text that Confluence builds from other pages (page
          lists, includes, Jira) was replaced by a link to the page.
        </Note>
      )}
    </div>
  )
}

export interface ImportStepProps {
  api: Api
  open: KnowledgeImportRow | undefined
  runs: ReturnType<typeof useImportRuns>
}

export function ImportStep({ api, open, runs }: ImportStepProps) {
  const queryClient = useQueryClient()
  const [chosen, setChosen] = useState('')
  const [dismissed, setDismissed] = useState('')
  const id = open?.id
  const inventoried = open?.state === 'inventory_done'
  const report = useQuery({
    queryKey: [...KNOWLEDGE_IMPORT_REPORT_KEY, id, open?.updated_at],
    queryFn: () => api.report(id as string),
    enabled: id !== undefined && inventoried,
  })
  const refresh = () => queryClient.invalidateQueries({ queryKey: KNOWLEDGE_IMPORT_RUNS_KEY })
  const plan = useMutation({
    meta: { errorShownInline: true, success: { inPlace: true } },
    mutationFn: (args: { space: string; fresh: boolean }) =>
      api.startPlan(id as string, args.space, args.fresh),
    onSuccess: () => void refresh(),
  })
  const start = useMutation({
    meta: { errorShownInline: true, success: { inPlace: true } },
    mutationFn: (args: { space: string; planId?: string }) =>
      api.startRun(id as string, args.space, args.planId),
    onSuccess: () => void refresh(),
  })
  const verify = useMutation({
    meta: { errorShownInline: true, success: { inPlace: true } },
    mutationFn: (space: string) => api.startVerification(id as string, space),
    onSuccess: () => void refresh(),
  })
  const cancel = useMutation({
    meta: { errorShownInline: true, success: { inPlace: true } },
    mutationFn: (runId: string) => api.cancelRun(id as string, runId),
    onSuccess: () => void refresh(),
  })
  const items = useMemo(() => spaceItems(report.data?.report?.spaces ?? []), [report.data])
  const selected = chosen || items[0]?.value || ''
  const latest = runs.data?.runs[0]
  const active = latest !== undefined && isRunActive(latest)
  const previous = runs.data?.runs.find((run) => run.space_id === selected && run.mode === 'import')
  const verification = runs.data?.runs.find(
    (run) => run.space_id === selected && run.mode === 'verify',
  )
  const currentCheck =
    verification !== undefined &&
    previous !== undefined &&
    verification.verified_import_run_id === previous.id
      ? verification
      : undefined
  const staleCheck = verification !== undefined && currentCheck === undefined

  if (!open || !inventoried) {
    return (
      <StateView state="empty" message="Run the inventory to the end on the previous step first." />
    )
  }
  if (report.isPending || runs.isPending) return <StateView state="loading" />
  if (report.isError)
    return (
      <FailedState
        message={importErrorMessage(report.error)}
        onRetry={() => void report.refetch()}
      />
    )
  if (runs.isError)
    return (
      <FailedState message={importErrorMessage(runs.error)} onRetry={() => void runs.refetch()} />
    )
  if (active && latest) {
    return (
      <div className="tw:flex tw:flex-col tw:gap-4">
        <ProgressView
          run={latest}
          cancelling={cancel.isPending}
          cancel={() => cancel.mutate(latest.id)}
        />
        {cancel.isError && (
          <FailedState
            message={importErrorMessage(cancel.error)}
            onRetry={() => cancel.mutate(latest.id)}
          />
        )}
      </div>
    )
  }
  if (latest?.mode === 'preview' && latest.state === 'done' && dismissed !== latest.id) {
    return (
      <PlanView
        run={latest}
        busy={start.isPending || plan.isPending}
        startError={start.isError ? start.error : null}
        onConfirm={() => start.mutate({ space: latest.space_id, planId: latest.id })}
        onCheckAgain={() => {
          setDismissed(latest.id)
          plan.mutate({ space: latest.space_id, fresh: false })
        }}
        onBack={() => {
          setChosen(latest.space_id)
          setDismissed(latest.id)
        }}
      />
    )
  }
  const chosenSpace = items.find((item) => item.value === selected)
  const heldArtifacts = (previous?.artifacts ?? []).filter((a) => a.artifact_id !== null)
  const canImportAgain =
    previous?.state === 'done' &&
    heldArtifacts.length > 0 &&
    heldArtifacts.every((a) => a.artifact_trashed)
  const canContinue = previous !== undefined && previous.artifacts.length > 0
  const label = canContinue
    ? previous.state === 'done'
      ? 'Import again'
      : 'Run the import again'
    : latest?.mode === 'preview' && latest.space_id === selected && latest.state !== 'done'
      ? 'Check the plan again'
      : 'Check the plan'
  const busy = plan.isPending || start.isPending || verify.isPending
  const canVerify = previous !== undefined && previous.artifacts.some((a) => a.artifact_id !== null)
  const begin = () =>
    canContinue ? start.mutate({ space: selected }) : plan.mutate({ space: selected, fresh: false })
  return (
    <div className="tw:flex tw:flex-col tw:gap-4">
      <Note tone="neutral">
        The import copies one Space into artifacts, with all versions, comments and files. The Space
        becomes a Space in Artifacts, and a page with many pages under it becomes a nested Space.
        You see the plan and confirm before anything is created. Only you can see the result. Pages
        with a restriction in Confluence, and the pages under them, are left out and listed.
      </Note>
      {latest &&
        latest.mode !== 'verify' &&
        (latest.mode === 'import' || latest.state !== 'done') && <ResultView run={latest} />}
      {items.length === 0 ? (
        <StateView state="empty" message="The inventory found no Space that can be imported." />
      ) : (
        <>
          <ChoiceList label="Space to import" items={items} value={selected} onChange={setChosen} />
          {previous?.state === 'done' && (
            <Note tone="neutral">
              This Space was imported before. Running it again skips what is already imported and
              imports only what is missing.
            </Note>
          )}
          {plan.isError && (
            <FailedState
              message={importErrorMessage(plan.error)}
              onRetry={() => plan.mutate({ space: selected, fresh: false })}
            />
          )}
          {start.isError && (
            <FailedState
              message={importErrorMessage(start.error)}
              onRetry={() => start.mutate({ space: selected })}
            />
          )}
          {verify.isError && (
            <FailedState
              message={importErrorMessage(verify.error)}
              onRetry={() => verify.mutate(selected)}
            />
          )}
          <div className="tw:flex tw:gap-2">
            <Button
              type="button"
              variant="primary"
              disabledReason={
                !selected ? 'Pick a Space first' : busy ? 'Starting, one moment.' : undefined
              }
              onClick={begin}
            >
              {label}
            </Button>
            {canVerify && (
              <Button
                type="button"
                variant="secondary"
                disabledReason={busy ? 'Starting, one moment.' : undefined}
                onClick={() => verify.mutate(selected)}
              >
                Verify
              </Button>
            )}
          </div>
          {canVerify && staleCheck && (
            <Note tone="neutral">
              This Space was imported again after the last check. Verify it again to check what is
              imported now.
            </Note>
          )}
          {canVerify && !verification && (
            <Note tone="neutral">
              Verify reads the Space in Confluence again and checks that every page, version,
              comment, link and file arrived unchanged. It changes nothing.
            </Note>
          )}
          {currentCheck && id !== undefined && (
            <VerificationView
              run={currentCheck}
              importId={id}
              status={runMark(currentCheck)}
              message={currentCheck.state !== 'done' ? errorText(currentCheck.error) : null}
            />
          )}
          {canImportAgain && (
            <div>
              <Note tone="neutral">
                Every artifact imported from {chosenSpace?.title ?? 'this Space'} is in the trash.
                You can import the Space again as new artifacts; you will see the plan first.
              </Note>
              <Button
                type="button"
                variant="secondary"
                disabledReason={busy ? 'Starting, one moment.' : undefined}
                onClick={() => plan.mutate({ space: selected, fresh: true })}
              >
                Check the plan to import again
              </Button>
            </div>
          )}
        </>
      )}
    </div>
  )
}

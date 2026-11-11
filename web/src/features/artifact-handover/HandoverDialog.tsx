import { Button, FormGroup, Label } from '@keboola/design'
import { useInfiniteQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useRef, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { DialogShell, IndexBody, LoadMore, Note, type Column } from '../../patterns'
import type { PersonOption } from '../../patterns/PersonPicker'
import { pluralize } from '../../patterns/pluralize'
import { toast } from '../../patterns/toast'
import { handoverApi } from './api'
import { AdminPersonPicker } from './AdminPersonPicker'
import { artifactTitle, countWarnings, outcomeText, personName, warningLines } from './copy'
import { mergeRuns, runReassign } from './runReassign'
import type {
  HandoverPerson,
  OwnedArtifact,
  ReassignRequest,
  ReassignResult,
  ReassignRun,
} from './types'

export const OWNED_KEY = ['artifact-handover', 'owned'] as const

type Phase = 'pick' | 'confirm' | 'done'

const DATA_WORDS: Record<string, string> = {
  none: 'No live data',
  viewer: 'Per reader',
  shared: 'Shared',
}

const ARTIFACT_COLUMNS: Column<OwnedArtifact>[] = [
  {
    id: 'title',
    header: 'Artifact',
    cell: (row) => <strong>{artifactTitle(row)}</strong>,
  },
  {
    id: 'data',
    header: 'Data',
    cell: (row) =>
      row.details_hidden || !row.data_mode ? '—' : (DATA_WORDS[row.data_mode] ?? row.data_mode),
  },
  {
    id: 'warnings',
    header: 'What changes',
    cell: (row) =>
      row.details_hidden || row.warnings == null ? (
        <span className="index-cell-muted">Not visible to you</span>
      ) : row.warnings.length === 0 ? (
        <span className="index-cell-muted">Nothing special</span>
      ) : (
        row.warnings.map((warning) => <p key={warning.code}>{warning.message}</p>)
      ),
  },
]

const RESULT_COLUMNS: Column<ReassignResult>[] = [
  { id: 'title', header: 'Artifact', cell: (row) => <strong>{artifactTitle(row)}</strong> },
  {
    id: 'outcome',
    header: 'Result',
    cell: (row) =>
      row.warnings == null
        ? `${outcomeText(row.outcome, row.error)} (not checked)`
        : outcomeText(row.outcome, row.error),
  },
]

function RunSummary({ run }: { run: ReassignRun }) {
  const parts = [
    `${pluralize(run.moved, 'artifact')} moved`,
    run.alreadyOwned > 0 ? `${run.alreadyOwned} already owned` : null,
    run.skipped > 0 ? `${run.skipped} skipped` : null,
    run.failed > 0 ? `${run.failed} failed` : null,
  ].filter(Boolean)
  const remaining = run.remaining
  return (
    <Note tone={run.failed > 0 || run.error || (remaining ?? 0) > 0 ? 'warn' : 'neutral'}>
      {parts.join(', ')}.{' '}
      {remaining === null
        ? 'Could not tell how many are still owned.'
        : remaining === 0
          ? 'Nothing is left with the previous owner.'
          : `${pluralize(remaining, 'artifact is', 'artifacts are')} still owned by the previous owner.`}
      {run.unresolved.length > 0
        ? ` ${pluralize(run.unresolved.length, 'artifact has', 'artifacts have')} no confirmed result yet; trying again is safe.`
        : ''}
      {run.error ? ` ${run.error}` : ''}
    </Note>
  )
}

export function HandoverDialog({
  api,
  person,
  title,
  onClose,
  onChanged,
}: {
  api: ApiClient
  person: HandoverPerson
  title?: string
  onClose: () => void
  onChanged?: () => void
}) {
  const client = useMemo(() => handoverApi(api), [api])
  const queryClient = useQueryClient()
  const [phase, setPhase] = useState<Phase>('pick')
  const [newOwner, setNewOwner] = useState<PersonOption | null>(null)
  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set())
  const [scope, setScope] = useState<'all' | 'selected'>('all')
  const [run, setRun] = useState<ReassignRun | null>(null)
  const [problem, setProblem] = useState<string | undefined>()
  const [lastRequest, setLastRequest] = useState<ReassignRequest | null>(null)
  const unmounted = useRef(false)
  useEffect(() => {
    unmounted.current = false
    return () => {
      unmounted.current = true
    }
  }, [])

  const owned = useInfiniteQuery({
    queryKey: [...OWNED_KEY, person.id],
    queryFn: ({ pageParam }) => client.ownedBy(person.id, pageParam),
    initialPageParam: null as string | null,
    getNextPageParam: (last) => (last.has_more ? (last.next_cursor ?? undefined) : undefined),
    staleTime: 0,
  })
  const rows = useMemo(() => owned.data?.pages.flatMap((page) => page.data) ?? [], [owned.data])
  const head = owned.data?.pages[0]
  const total = head?.artifact_count ?? 0
  const canReassign = head?.can_reassign === true

  const reassign = useMutation({
    mutationFn: ({ request }: { request: ReassignRequest; previous: ReassignRun | null }) =>
      runReassign(client, request, () => unmounted.current),
    onMutate: ({ request }) => setLastRequest(request),
    onSuccess: (next, { request, previous }) => {
      void queryClient.invalidateQueries({ queryKey: OWNED_KEY })
      void queryClient.invalidateQueries({ queryKey: ['artifact-handover', 'owners'] })
      onChanged?.()
      if (unmounted.current) return
      const result = previous ? mergeRuns(previous, next, request.ids === null) : next
      setRun(result)
      setPhase('done')
      toast.success(
        result.error || result.failed > 0
          ? `${pluralize(result.moved, 'artifact')} moved, some need another look`
          : `${pluralize(result.moved, 'artifact')} moved`,
      )
      setSelected(new Set())
    },
  })

  const scopedRows = scope === 'all' ? rows : rows.filter((row) => selected.has(row.id))
  const hidden =
    scope === 'all'
      ? (head?.hidden_count ?? 0)
      : scopedRows.filter((row) => row.details_hidden).length
  const lines = [
    ...warningLines(scope === 'all' ? (head?.warning_counts ?? {}) : countWarnings(scopedRows)),
    ...(hidden > 0
      ? [`${pluralize(hidden, 'private artifact')} whose warnings you cannot see.`]
      : []),
  ]
  const count = scope === 'all' ? total : selected.size
  const name = personName(person)
  const ready = newOwner !== null && newOwner.id !== person.id

  const begin = (next: 'all' | 'selected') => {
    if (!ready) {
      setProblem('Pick the new owner first.')
      return
    }
    if (next === 'selected' && selected.size === 0) {
      setProblem('Tick the artifacts to move first.')
      return
    }
    setProblem(undefined)
    setScope(next)
    setPhase('confirm')
  }

  const state = owned.isPending
    ? 'loading'
    : owned.isError
      ? 'failed'
      : rows.length === 0
        ? 'empty'
        : 'ready'

  const dismiss = () => {
    if (!reassign.isPending) onClose()
  }

  let body
  let actions
  if (phase === 'done' && run) {
    body = (
      <>
        <RunSummary run={run} />
        <IndexBody
          columns={RESULT_COLUMNS}
          rows={run.results}
          rowKey={(row) => row.artifact_id}
          state={run.results.length === 0 ? 'empty' : 'ready'}
          messages={{ loading: 'Loading', empty: 'Nothing was attempted.' }}
        />
      </>
    )
    actions = (
      <>
        {((run.remaining ?? 0) > 0 || run.failed > 0 || run.error) && (
          <Button
            type="button"
            variant="secondary"
            disabled={reassign.isPending}
            onClick={() => setPhase('pick')}
          >
            Back to the artifacts
          </Button>
        )}
        {lastRequest && (run.unresolved.length > 0 || (lastRequest.ids === null && run.error)) && (
          <Button
            type="button"
            variant="secondary"
            disabled={reassign.isPending}
            onClick={() =>
              reassign.mutate({
                request: { ...lastRequest, ids: lastRequest.ids === null ? null : run.unresolved },
                previous: run,
              })
            }
          >
            {reassign.isPending ? 'Trying again…' : 'Try again'}
          </Button>
        )}
        <Button type="button" variant="primary" disabled={reassign.isPending} onClick={onClose}>
          Close
        </Button>
      </>
    )
  } else if (phase === 'confirm') {
    body = (
      <>
        <p>
          Hand over {pluralize(count, 'artifact')} from <strong>{name}</strong> to{' '}
          <strong>{newOwner ? personName(newOwner) : ''}</strong>?
          {scope === 'all' ? ' This covers everything they own, not only what is listed.' : ''}
        </p>
        {lines.length > 0 ? (
          <Note
            heading="What changes when they move"
            items={lines.map((line, index) => ({
              id: String(index),
              tone: 'warn' as const,
              title: line,
            }))}
          />
        ) : (
          <p>Nothing special changes beyond the owner.</p>
        )}
        <p>
          Sharing stays as it is, except the new owner's own direct share, which ownership replaces.
        </p>
      </>
    )
    actions = (
      <>
        <Button
          type="button"
          variant="invisible"
          disabled={reassign.isPending}
          onClick={() => setPhase('pick')}
        >
          Back
        </Button>
        <Button
          type="button"
          variant="primary"
          disabled={reassign.isPending}
          onClick={() =>
            reassign.mutate({
              request: {
                from: person.id,
                to: newOwner?.id ?? '',
                ids: scope === 'all' ? null : [...selected],
              },
              previous: null,
            })
          }
        >
          {reassign.isPending ? 'Handing over…' : `Hand over ${pluralize(count, 'artifact')}`}
        </Button>
      </>
    )
  } else {
    body = (
      <>
        {head && !canReassign && (
          <Note tone="warn">
            Only a super admin can move this person's artifacts, so nothing here can be handed over.
          </Note>
        )}
        <IndexBody
          columns={ARTIFACT_COLUMNS}
          rows={rows}
          rowKey={(row) => row.id}
          state={state}
          onRetry={() => void owned.refetch()}
          selection={
            canReassign
              ? {
                  selected,
                  onChange: setSelected,
                  label: (row) => `Select ${artifactTitle(row)}`,
                  headLabel: 'Select all shown',
                }
              : undefined
          }
          messages={{
            loading: 'Loading the artifacts',
            empty: `${name} owns no artifacts.`,
            failed: 'Could not load the artifacts.',
          }}
          footer={
            owned.hasNextPage ? (
              <LoadMore
                hasMore
                busy={owned.isFetchingNextPage}
                onLoad={() => void owned.fetchNextPage()}
                shown={{ count: rows.length, noun: `of ${total} artifacts` }}
              />
            ) : undefined
          }
        />
        {canReassign && total > 0 && (
          <FormGroup>
            <Label htmlFor="handover-new-owner">New owner</Label>
            <AdminPersonPicker
              api={api}
              id="handover-new-owner"
              label="New owner"
              blockInactive
              value={newOwner}
              onChange={setNewOwner}
              taken={(candidate) => (candidate.id === person.id ? 'The current owner' : null)}
            />
          </FormGroup>
        )}
      </>
    )
    actions = (
      <>
        <Button type="button" variant="invisible" onClick={onClose}>
          Close
        </Button>
        {canReassign && total > 0 && (
          <>
            <Button type="button" variant="secondary" onClick={() => begin('selected')}>
              Hand over selected ({selected.size})
            </Button>
            <Button type="button" variant="primary" onClick={() => begin('all')}>
              Hand over all ({total})
            </Button>
          </>
        )}
      </>
    )
  }

  return (
    <DialogShell
      open
      size="large"
      title={title ?? `Hand over the artifacts of ${name}`}
      error={problem}
      onDismiss={dismiss}
      initialFocusId={phase === 'pick' ? 'handover-new-owner' : undefined}
      actions={actions}
    >
      {body}
    </DialogShell>
  )
}

import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { lazy, Suspense, useState } from 'react'
import { useBrand } from '../../brand'
import {
  AppLink,
  ChatCard,
  ChatCardActions,
  ChatCardHead,
  Note,
  StateView,
  StatusMark,
} from '../../patterns'
import type { FormValues } from '../../patterns/FormPage'
import { formatUsd } from '../../patterns/numberFormat'
import { workflowError } from '../workflows/errors'
import { formAnswers, formValues } from '../workflows/formStart'
import { isOpen, runMark } from '../workflows/runs'
import { ServiceIcon } from '../workflows/ServiceWorkflows'
import { runCardKey, type RunCard, type RunCardRun, type WorkflowRunCardClient } from './api'

const RunCardFields = lazy(() => import('./RunCardFields'))

const POLL_MS = 4_000

type Kind = 'live' | 'test'

function headline(card: RunCard): string {
  const version =
    card.version === null || card.version === undefined ? null : `Version ${card.version}`
  const whose = card.instance
    ? 'Service workflow'
    : card.yours
      ? 'Yours'
      : card.owner_name
        ? `${card.owner_name}’s`
        : null
  return [version, whose].filter(Boolean).join(' · ')
}

function budget(card: RunCard): string | null {
  const usd =
    card.budget_usd === null || card.budget_usd === undefined ? NaN : Number(card.budget_usd)
  return Number.isFinite(usd) ? `Budget cap ${formatUsd(usd)} a run` : null
}

function RunLine({ run, label, known }: { run: RunCardRun; label: string; known: boolean }) {
  const mark = runMark({ state: run.state, cancel_requested_at: null })
  return (
    <p className="tw:m-0 tw:flex tw:flex-wrap tw:items-center tw:gap-2 tw:text-sm">
      <span>{label}</span>
      {known && <StatusMark tone={mark.tone} label={mark.label} />}
      <AppLink href={run.href}>
        {run.mode === 'test' ? 'Open the test run' : 'Open the run'}
      </AppLink>
    </p>
  )
}

export function WorkflowRunCard({
  card,
  client,
}: {
  card: RunCard
  client: WorkflowRunCardClient
}) {
  const brand = useBrand()
  const queryClient = useQueryClient()
  const key = runCardKey(card.artifact_id, card.offer_id)
  const query = useQuery({
    queryKey: key,
    queryFn: () => client.card(card),
    initialData: card,
    initialDataUpdatedAt: 0,
    retry: false,
    refetchInterval: (latest) => {
      const data = latest.state.data
      const runs = [data?.started_live, data?.started_test].filter((run) => run != null)
      return runs.some((run) => isOpen(run)) ? POLL_MS : false
    },
  })
  const current = query.data
  const fields = card.fields ?? null
  const [values, setValues] = useState<FormValues>(() => (fields ? formValues(fields) : {}))
  const [error, setError] = useState('')
  const [lastTest, setLastTest] = useState<RunCardRun | null>(null)
  const start = useMutation({
    mutationFn: async (kind: Kind): Promise<RunCardRun | null> => {
      const input = fields ? formAnswers(fields, values) : null
      const fresh = await client.card(current)
      queryClient.setQueryData(key, fresh)
      const right = kind === 'live' ? fresh.live : fresh.test
      if (fresh.activation_id !== card.activation_id || fresh.expired || !right.allowed) return null
      if (kind === 'test') return client.test(fresh, input)
      await client.run(fresh, input)
      return null
    },
    meta: { success: { inPlace: true }, errorShownInline: true },
    onMutate: () => setError(''),
    onSuccess: (run) => {
      if (run) setLastTest(run)
      void query.refetch()
    },
    onError: (failure: unknown) => {
      setError(workflowError(failure))
      void query.refetch()
    },
  })

  const used = current.started_live ?? null
  const outOfDate =
    !used && card.activation_id !== null && current.activation_id !== card.activation_id
  const expired = !used && (current.expired || card.expired)
  const refusal = current.refusal ?? null
  const status = used ? (
    <StatusMark tone="ready" label="Run started" />
  ) : expired ? (
    <StatusMark tone="stopped" label="Expired" />
  ) : outOfDate ? (
    <StatusMark tone="stopped" label="Out of date" />
  ) : null
  const open = !used && !expired && !outOfDate && refusal === null
  const busyKind = start.isPending ? start.variables : null
  const facts = [current.summary, budget(current)].filter(Boolean)
  const tested =
    lastTest && lastTest.id !== current.started_test?.id
      ? { run: lastTest, known: false }
      : current.started_test
        ? { run: current.started_test, known: true }
        : null

  return (
    <ChatCard label={`Run ${current.title}`}>
      <ChatCardHead
        mark={current.instance ? <ServiceIcon size={20} /> : undefined}
        title={current.title}
        sub={headline(outOfDate ? { ...current, version: card.version } : current) || undefined}
        status={status}
      />
      {facts.map((fact) => (
        <p key={fact} className="tw:m-0 tw:text-sm tw:text-muted-foreground">
          {fact}
        </p>
      ))}
      {open && fields && (
        <Suspense fallback={<StateView state="loading" message="Loading the form" />}>
          <RunCardFields offerId={card.offer_id} schema={fields} onValuesChange={setValues} />
        </Suspense>
      )}
      {tested && <RunLine run={tested.run} known={tested.known} label="Test run started" />}
      {used && <RunLine run={used} known label="Started by you" />}
      {!used && expired && (
        <p className="tw:m-0 tw:text-sm">
          This card is more than a day old. Ask again to run it, or{' '}
          <AppLink href={current.href}>open the workflow</AppLink>.
        </p>
      )}
      {!used && !expired && outOfDate && (
        <p className="tw:m-0 tw:text-sm">
          The workflow was activated again since this card was shown. Ask again to run the new
          version.
        </p>
      )}
      {!used && !expired && !outOfDate && refusal && (
        <Note tone="warn" heading="You can’t start this workflow now">
          {refusal.message}
        </Note>
      )}
      {error && (
        <Note tone="danger" heading="The run didn’t start">
          {error}
        </Note>
      )}
      {open && (
        <ChatCardActions
          note={current.instance ? `Runs as ${brand.full}` : 'Runs with your rights'}
        >
          <Button
            variant="secondary"
            size="small"
            disabled={start.isPending || !current.test.allowed}
            disabledReason={current.test.allowed ? undefined : (current.test.reason ?? undefined)}
            onClick={() => start.mutate('test')}
          >
            {busyKind === 'test' ? 'Starting…' : 'Test run'}
          </Button>
          <Button
            variant="primary"
            size="small"
            disabled={start.isPending || !current.live.allowed}
            disabledReason={current.live.allowed ? undefined : (current.live.reason ?? undefined)}
            onClick={() => start.mutate('live')}
          >
            {busyKind === 'live' ? 'Starting…' : 'Run'}
          </Button>
        </ChatCardActions>
      )}
    </ChatCard>
  )
}

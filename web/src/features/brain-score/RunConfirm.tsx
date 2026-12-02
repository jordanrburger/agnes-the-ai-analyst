import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { humanError } from '../../api/errorMessages'
import { unwrap } from '../../api/errors'
import type { Bootstrap } from '../../bootstrap'
import { brandNames } from '../../brand'
import { ConfirmAction } from '../../patterns/ConfirmAction'
import { FactList } from '../../patterns/FactList'
import { Note } from '../../patterns/Note'
import { formatNumber, formatUsd } from '../../patterns/numberFormat'
import { pluralize } from '../../patterns/pluralize'
import { brainScoreKeys, SETS_PREFIX, type RunPlan, type SetDetail, type RunDetail } from './api'
import { BUDGET_INVALID, RunBudgetField, runBudget } from './RunBudgetField'
import { personaName } from './setView'

const isPlan = (body: object): body is RunPlan => 'estimate_usd' in body

function startRun(api: ApiClient, setId: string, confirm: boolean, key: string, budget?: number) {
  return unwrap(
    api.POST('/api/admin/brain-score/sets/{set_id}/runs', {
      params: { path: { set_id: setId } },
      body: confirm
        ? { confirm: true, idempotency_key: key, budget_usd: budget }
        : { confirm: false },
    }),
  )
}

const newKey = (): string => crypto.randomUUID()

export function RunConfirm({
  api,
  bootstrap,
  set,
  open,
  onClose,
  onStarted,
}: {
  api: ApiClient
  bootstrap: Pick<Bootstrap, 'instance'>
  set: SetDetail
  open: boolean
  onClose: () => void
  onStarted: (runId: string) => void
}) {
  const queryClient = useQueryClient()
  const setId = set.set.id
  const [key, setKey] = useState(newKey)
  const [budgetText, setBudgetText] = useState<string | null>(null)
  useEffect(() => {
    if (!open) {
      setKey(newKey())
      setBudgetText(null)
    }
  }, [open])
  const plan = useQuery({
    queryKey: [...brainScoreKeys.set(setId), 'plan', key],
    queryFn: async (): Promise<RunPlan> => {
      const body = await startRun(api, setId, false, key)
      return body as RunPlan
    },
    enabled: open,
    gcTime: 0,
    retry: false,
    refetchOnWindowFocus: false,
  })
  const start = useMutation({
    mutationFn: (budget: number | undefined) => startRun(api, setId, true, key, budget),
    meta: { success: 'Run started.', errorShownInline: true },
    onSuccess: (started) => {
      if (isPlan(started)) return
      void queryClient.invalidateQueries({ queryKey: brainScoreKeys.set(setId) })
      void queryClient.invalidateQueries({ queryKey: SETS_PREFIX })
      start.reset()
      onClose()
      onStarted(started.run_id)
    },
  })
  const close = () => {
    start.reset()
    onClose()
  }
  const brand = brandNames(bootstrap.instance).full
  const data = plan.data
  const blocked = data?.blocked_personas ?? []
  const blockedIds = new Set(blocked.map((b) => b.persona_id))
  const askedAs = set.personas.filter((p) => !blockedIds.has(p.id)).map(personaName)
  const error = start.error ?? plan.error
  const budgetValue = budgetText ?? ''
  const budget = runBudget(budgetValue)
  return (
    <ConfirmAction
      open={open}
      tone="primary"
      title={`Run ${set.set.title}?`}
      body={`${brand} answers each question as each person it lists. The instance pays.`}
      confirmLabel="Run"
      busyLabel="Starting…"
      busy={start.isPending}
      confirmDisabled={!data || budget === 'invalid'}
      confirmDisabledReason={data && budget === 'invalid' ? BUDGET_INVALID : undefined}
      loading={!data && !plan.error ? 'Pricing the run' : undefined}
      error={error ? humanError(error) : undefined}
      onCancel={close}
      onConfirm={() => {
        if (data && budget !== 'invalid')
          start.mutate(budget ?? (data.budget_usd > 0 ? data.budget_usd : undefined))
      }}
    >
      {data && (
        <div className="tw:flex tw:flex-col tw:gap-3">
          <FactList
            layout="rows"
            label="Run"
            facts={[
              {
                label: 'Answers',
                value: `${formatNumber(data.answers)} (${pluralize(data.questions, 'question')}, ${pluralize(data.people, 'person', 'people')})`,
              },
              { label: 'Estimated cost', value: `about ${formatUsd(data.estimate_usd)}` },
              ...(askedAs.length > 0 ? [{ label: 'Asked as', value: askedAs.join(', ') }] : []),
            ]}
          />
          <RunBudgetField
            value={budgetValue}
            onChange={setBudgetText}
            estimate={data.estimate_usd}
            instanceDefault={data.budget_usd}
          />
          {blocked.length > 0 && (
            <Note
              heading="Left out of this run"
              items={blocked.map((b) => ({
                id: b.persona_id,
                tone: 'warn' as const,
                title: `${b.label}: ${b.reason}`,
              }))}
            />
          )}
        </div>
      )}
    </ConfirmAction>
  )
}

export function StopRunConfirm({
  api,
  run,
  open,
  onClose,
}: {
  api: ApiClient
  run: RunDetail['run'] | undefined
  open: boolean
  onClose: () => void
}) {
  const queryClient = useQueryClient()
  const stop = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST('/api/admin/brain-score/runs/{run_id}/cancel', {
          params: { path: { run_id: run!.id } },
        }),
      ),
    meta: {
      success: (data: unknown) =>
        (data as { cancelled?: boolean }).cancelled === false
          ? 'This run had already ended.'
          : 'Run stopped.',
      errorShownInline: true,
    },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: brainScoreKeys.run(run!.id) })
      void queryClient.invalidateQueries({ queryKey: brainScoreKeys.set(run!.set_id) })
      void queryClient.invalidateQueries({ queryKey: SETS_PREFIX })
      stop.reset()
      onClose()
    },
  })
  const close = () => {
    stop.reset()
    onClose()
  }
  return (
    <ConfirmAction
      open={open && run !== undefined}
      tone="danger"
      title="Stop this run?"
      body="Answers already graded stay. The run is marked incomplete and gets no score."
      confirmLabel="Stop run"
      busyLabel="Stopping…"
      busy={stop.isPending}
      error={stop.error ? humanError(stop.error) : undefined}
      onCancel={close}
      onConfirm={() => stop.mutate()}
    />
  )
}

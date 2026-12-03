import { Button, FormGroup, Label, RadioGroup, TextInput } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useId, useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { FactList, Note, StateView } from '../../patterns'
import { DialogShell } from '../../patterns/DialogShell'
import { toast } from '../../patterns/toast'
import { autonomyApi } from '../agent-settings/autonomyApi'
import { mutationError, type Execution } from '../agent-settings/autonomyModel'
import { autonomyKey } from '../agent-settings/useAutonomy'
import { workflowsApi } from '../workflows/api'
import { workflowError } from '../workflows/errors'
import { ALL_OF, LIST_KEY } from '../workflows/keys'
import { disclosuresOf } from '../workflows/useControls'
import {
  QUICK_PICKS,
  agentScopeNotes,
  amountProblem,
  answerHint,
  limitsOf,
  parseAmount,
  stepSaveLabel,
  stepScopeNotes,
  stepScopeOps,
  usd,
  type BudgetScope,
  type BudgetStop,
} from './raiseBudget'

export interface BudgetWorkflowStep {
  workflowId: string
  stepName: string
  stepTitle: string
  stepUsd: number | null
  stepDefaultUsd: number | null
  workflowUsd: number | null
  headVersion: number
  activates: boolean
  newerDraft?: boolean
  canSave: boolean
  ownerName: string
  activeActivationId: string | null
}

class NotSaved extends Error {}

const AGENT_SCOPE_WORDS =
  'Applies at once to its chats and schedules and to the next runs of every workflow that uses it, active ones included. A step that is already running keeps the budget it started with.'

const BORROWED_WORDS =
  'This step uses a copy of an agent lent to the workflow, so its run budget is the one it was lent with. Raise the step’s own budget instead.'

function stepScopeWords(step: BudgetWorkflowStep, nextVersion: number): string {
  if (step.newerDraft)
    return `Saves version ${nextVersion} of the workflow with the new budget and leaves the active version as it is, because newer saved changes are not active yet. Activate it from the workflow page, where you review all the changes.`
  return step.activates
    ? `Saves version ${nextVersion} of the workflow with the new budget and activates it.`
    : `Saves version ${nextVersion} of the workflow with the new budget. ${step.ownerName} activates it; until then the active version keeps its budget.`
}

function agentBody(data: Execution, amount: number) {
  const stored = data.profile
  return {
    sandbox_template: stored?.sandbox_template ?? null,
    egress_allow: stored?.egress_allow ?? [],
    max_turns: stored?.max_turns ?? null,
    tool_timeout_s: stored?.tool_timeout_s ?? null,
    max_run_minutes: stored?.max_run_minutes ?? null,
    run_budget_usd: amount,
  }
}

export function RaiseBudgetDialog({
  api,
  open,
  onClose,
  stop,
  agentId,
  agentDirty,
  step,
}: {
  api: ApiClient
  open: boolean
  onClose: () => void
  stop: BudgetStop | null
  agentId: string | null
  agentDirty?: boolean
  step?: BudgetWorkflowStep
}) {
  const ids = { amount: useId(), scope: useId() }
  const queryClient = useQueryClient()
  const agents = useMemo(() => autonomyApi(api), [api])
  const workflows = useMemo(() => workflowsApi(api), [api])
  const execution = useQuery({
    queryKey: autonomyKey(agentId ?? '', 'execution'),
    queryFn: () => agents.execution(agentId ?? ''),
    enabled: open && !!agentId,
    retry: false,
  })
  const agentOffered = !!execution.data
  const loadingAgent = open && !!agentId && execution.isLoading
  const stepOffered = !!step?.canSave
  const [picked, setPicked] = useState<BudgetScope | null>(null)
  const scope: BudgetScope | null =
    picked ?? (stepOffered && stop?.stoppedBy !== 'agent' ? 'step' : agentOffered ? 'agent' : null)
  const [typed, setTyped] = useState('')
  const [error, setError] = useState<string | undefined>()
  const ceiling = execution.data?.policy.run_budget_usd_ceiling ?? stop?.ceilingUsd ?? null
  const agentUsd = execution.data
    ? (execution.data.effective?.run_budget_usd ?? null)
    : (stop?.agentUsd ?? null)
  const answerMax = stop?.answerMaxUsd ?? execution.data?.answer_max_usd ?? null
  const amount = parseAmount(typed)
  const problem = typed === '' ? undefined : amountProblem(amount, ceiling)
  const nextVersion = (step?.headVersion ?? 0) + 1

  const close = () => {
    setTyped('')
    setPicked(null)
    setError(undefined)
    onClose()
  }

  const raiseAgent = useMutation({
    mutationFn: async (value: number) => {
      if (!agentId || !execution.data) throw new Error('agent')
      return agents.saveExecution(agentId, agentBody(execution.data, value))
    },
    onSuccess: (fresh, value) => {
      if (agentId) queryClient.setQueryData(autonomyKey(agentId, 'execution'), fresh)
      toast.success(`The agent's run budget is now ${usd(value)}`)
      close()
    },
    onError: (failure: unknown) =>
      setError(mutationError(failure, "Could not raise the agent's run budget. Try again.")),
  })

  const raiseStep = useMutation({
    mutationFn: async (value: number) => {
      if (!step) throw new Error('step')
      const preview = await workflows.previewEdits(step.workflowId, {
        base_version: step.headVersion,
        ops: stepScopeOps(step.stepName, value, step.workflowUsd),
      })
      if (!preview.valid)
        throw new NotSaved(preview.errors[0]?.message ?? 'The new budget does not pass the check.')
      const saved = await workflows.saveVersion(
        step.workflowId,
        preview.yaml,
        preview.base_version,
        `Budget for ${step.stepTitle} raised to ${usd(value)}`,
      )
      if (!step.activates) return { version: saved.version_number, activated: false, refused: null }
      try {
        const readiness = await workflows.readiness(step.workflowId, false, saved.version_number)
        const reusable = new Set(readiness.reusable_acknowledgements ?? [])
        const required = disclosuresOf(readiness).map((item) => item.id)
        if (!required.every((id) => reusable.has(id)))
          return {
            version: saved.version_number,
            activated: false,
            refused: 'It needs new acknowledgements.',
          }
        await workflows.activate(
          step.workflowId,
          saved.version_number,
          required,
          '',
          step.activeActivationId,
        )
        return { version: saved.version_number, activated: true, refused: null }
      } catch (failure) {
        return { version: saved.version_number, activated: false, refused: workflowError(failure) }
      }
    },
    onSuccess: async (result) => {
      if (step) {
        await Promise.all([
          queryClient.invalidateQueries({ queryKey: ALL_OF(step.workflowId) }),
          queryClient.invalidateQueries({ queryKey: LIST_KEY }),
        ])
      }
      if (result.refused)
        toast.error(
          `Version ${result.version} is saved but not active: ${result.refused} Activate it from the Versions tab.`,
        )
      else
        toast.success(
          result.activated
            ? `Version ${result.version} is active with the new budget`
            : `Version ${result.version} is saved. ${step?.ownerName ?? 'The owner'} activates it.`,
        )
      close()
    },
    onError: (failure: unknown) =>
      setError(failure instanceof NotSaved ? failure.message : workflowError(failure)),
  })

  const busy = raiseAgent.isPending || raiseStep.isPending
  const limits = limitsOf({
    stop,
    stepUsd: step?.stepUsd ?? stop?.stepUsd ?? null,
    stepDefaultUsd: step?.stepDefaultUsd ?? stop?.stepDefaultUsd ?? null,
    agentUsd,
    workflowUsd: step?.workflowUsd ?? null,
    ceilingUsd: ceiling,
    withStep: !!step,
  })
  const notes =
    scope === 'step'
      ? stepScopeNotes({ amount, workflowUsd: step?.workflowUsd ?? null, agentUsd })
      : scope === 'agent' && step
        ? agentScopeNotes({
            amount,
            stepUsd: step.stepUsd,
            stepDefaultUsd: step.stepDefaultUsd,
            workflowUsd: step.workflowUsd,
          })
        : []
  const blocked = !scope
    ? 'Pick what to raise first.'
    : typed === ''
      ? 'Type an amount first.'
      : problem
        ? problem
        : scope === 'agent' && agentDirty
          ? 'Save or revert the changes in Execution first.'
          : busy
            ? 'Saving…'
            : undefined
  const save = () => {
    if (amount === null || !scope) return
    setError(undefined)
    if (scope === 'agent') raiseAgent.mutate(amount)
    else raiseStep.mutate(amount)
  }
  const label =
    scope === 'step'
      ? stepSaveLabel(nextVersion, !!step?.activates)
      : "Raise the agent's run budget"
  const hint = answerHint(answerMax, stop?.answerModel)

  return (
    <DialogShell
      open={open}
      title="Raise the budget"
      onDismiss={close}
      dirty={typed !== ''}
      error={error}
      initialFocusId={ids.amount}
      actions={
        <>
          <Button type="button" variant="invisible" onClick={close}>
            Cancel
          </Button>
          <Button type="button" disabledReason={blocked} onClick={save}>
            {busy ? 'Saving…' : label}
          </Button>
        </>
      }
    >
      <FactList
        label="Limits that apply"
        layout="properties"
        facts={limits.map((row) => ({
          key: row.key,
          label: row.label,
          value: row.stopped ? `${row.value} · stopped this run` : row.value,
          ...(row.stopped ? { tone: 'danger' as const } : {}),
        }))}
      />
      {loadingAgent && <StateView state="loading" message="Loading the agent's run budget…" />}
      {stop?.agentBorrowed && <p className="tw:m-0 tw:text-sm">{BORROWED_WORDS}</p>}
      {stepOffered && agentOffered && step ? (
        <FormGroup>
          <Label id={ids.scope}>What to raise</Label>
          <RadioGroup<BudgetScope>
            variant="radio-block"
            orientation="vertical"
            aria-labelledby={ids.scope}
            value={scope ?? undefined}
            disabled={busy}
            onValueChange={(next) => setPicked(next)}
          >
            <RadioGroup.Item value="step" description={stepScopeWords(step, nextVersion)}>
              Only this step
            </RadioGroup.Item>
            <RadioGroup.Item value="agent" description={AGENT_SCOPE_WORDS}>
              The agent's run budget
            </RadioGroup.Item>
          </RadioGroup>
        </FormGroup>
      ) : scope === 'step' && step ? (
        <p className="tw:m-0 tw:text-sm">{stepScopeWords(step, nextVersion)}</p>
      ) : scope === 'agent' ? (
        <p className="tw:m-0 tw:text-sm">{AGENT_SCOPE_WORDS}</p>
      ) : (
        !loadingAgent && (
          <Note tone="neutral" heading="You can't raise these budgets">
            {step
              ? `An Editor of this workflow can raise the step's budget, and the agent's owner its run budget. Ask ${step.ownerName}.`
              : "Only the agent's owner can change its run budget."}
          </Note>
        )
      )}
      {scope && (
        <FormGroup>
          <Label htmlFor={ids.amount}>New budget (USD)</Label>
          <TextInput
            id={ids.amount}
            value={typed}
            inputMode="decimal"
            autoComplete="off"
            placeholder="2"
            disabled={busy}
            onValueChange={(value) => setTyped(value)}
          />
          <span className="tw:flex tw:flex-wrap tw:gap-2">
            {QUICK_PICKS.map((pick) => (
              <Button
                key={pick}
                type="button"
                variant="secondary"
                size="small"
                disabled={busy}
                onClick={() => setTyped(String(pick))}
              >
                {usd(pick)}
              </Button>
            ))}
          </span>
          {problem ? (
            <FormGroup.Error>{problem}</FormGroup.Error>
          ) : (
            hint && <FormGroup.Help>{hint}</FormGroup.Help>
          )}
        </FormGroup>
      )}
      {notes.map((line) => (
        <p key={line} className="tw:m-0 tw:text-sm">
          {line}
        </p>
      ))}
    </DialogShell>
  )
}

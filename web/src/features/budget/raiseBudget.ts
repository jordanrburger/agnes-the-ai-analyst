import { formatUsd, parseAmountInput } from '../../patterns/numberFormat'

export const BUDGET_STOP_CODE = 'step_budget_reached'

export const QUICK_PICKS = [1, 2, 5] as const

export type BudgetScope = 'step' | 'agent'

export type StoppedBy = 'step' | 'agent' | 'ceiling'

export interface BudgetStop {
  limitUsd: number | null
  stoppedBy: StoppedBy | null
  stepUsd: number | null
  stepDefaultUsd: number | null
  agentUsd: number | null
  agentAppliedUsd: number | null
  ceilingUsd: number | null
  agentId: string | null
  agentBorrowed: boolean
  answerMaxUsd: number | null
  answerModel: string | null
  spentUsd: number | null
}

export interface BudgetLimit {
  key: 'step' | 'agent' | 'workflow' | 'ceiling'
  label: string
  value: string
  stopped: boolean
}

function num(value: unknown): number | null {
  if (typeof value === 'number' && Number.isFinite(value)) return value
  if (typeof value === 'string' && value.trim() !== '' && Number.isFinite(Number(value)))
    return Number(value)
  return null
}

function obj(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null
}

export function budgetStopOf(decision: unknown): BudgetStop | null {
  const body = obj(decision)
  if (!body || body.error_code !== BUDGET_STOP_CODE) return null
  const budget = obj(body.budget) ?? {}
  const by = budget.stopped_by
  return {
    limitUsd: num(budget.limit_usd),
    stoppedBy: by === 'step' || by === 'agent' || by === 'ceiling' ? by : null,
    stepUsd: num(budget.step_usd),
    stepDefaultUsd: num(budget.step_default_usd),
    agentUsd: num(budget.agent_usd),
    agentAppliedUsd: num(budget.agent_applied_usd),
    ceilingUsd: num(budget.ceiling_usd),
    agentId: typeof budget.agent_id === 'string' && budget.agent_id ? budget.agent_id : null,
    agentBorrowed: budget.agent_borrowed === true,
    answerMaxUsd: num(budget.answer_max_usd),
    answerModel:
      typeof budget.answer_model === 'string' && budget.answer_model ? budget.answer_model : null,
    spentUsd: num(budget.spent_usd),
  }
}

export function raiseLabel(stop: BudgetStop): string {
  return stop.stoppedBy === 'agent' || stop.stoppedBy === 'ceiling'
    ? 'Raise the budget'
    : 'Raise the step budget'
}

export function rawAnswerOf(decision: unknown): { text: string; truncated: boolean } | null {
  const body = obj(decision)
  const text = body?.raw_answer
  if (typeof text !== 'string' || text === '') return null
  return { text, truncated: body?.raw_answer_truncated === true }
}

export function usd(amount: number): string {
  return formatUsd(amount, amount > 0 && amount < 0.1 ? 4 : 2)
}

export function spentLine(stop: BudgetStop): string | null {
  if (stop.limitUsd === null) return null
  const spent = stop.spentUsd ?? stop.limitUsd
  return `Spent ${usd(spent)} of ${usd(stop.limitUsd)}`
}

export function spentShare(stop: BudgetStop): number {
  if (stop.limitUsd === null || stop.limitUsd <= 0) return 100
  return Math.min(100, ((stop.spentUsd ?? stop.limitUsd) / stop.limitUsd) * 100)
}

export function limitsOf(input: {
  stop: BudgetStop | null
  stepUsd?: number | null
  stepDefaultUsd?: number | null
  agentUsd: number | null
  workflowUsd?: number | null
  ceilingUsd: number | null
  withStep: boolean
}): BudgetLimit[] {
  const by = input.stop?.stoppedBy ?? null
  const rows: BudgetLimit[] = []
  if (input.withStep) {
    const own = input.stepUsd ?? null
    const fallback = input.stepDefaultUsd ?? null
    rows.push({
      key: 'step',
      label: 'Budget for this step',
      value:
        own !== null ? usd(own) : fallback !== null ? `Not set, so ${usd(fallback)}` : 'Not set',
      stopped: by === 'step',
    })
  }
  rows.push({
    key: 'agent',
    label: "The agent's run budget",
    value: input.agentUsd !== null ? usd(input.agentUsd) : 'Not set',
    stopped: by === 'agent',
  })
  if (input.withStep)
    rows.push({
      key: 'workflow',
      label: "The workflow's budget per run",
      value: input.workflowUsd != null ? usd(input.workflowUsd) : 'Not set',
      stopped: false,
    })
  rows.push({
    key: 'ceiling',
    label: 'The most your admin allows',
    value: input.ceilingUsd !== null ? usd(input.ceilingUsd) : 'Not known',
    stopped: by === 'ceiling',
  })
  return rows
}

export function parseAmount(text: string): number | null {
  return text.trim() === '' ? null : parseAmountInput(text)
}

export function amountProblem(
  amount: number | null,
  ceilingUsd: number | null,
): string | undefined {
  if (amount === null) return 'Type an amount in USD, such as 2.'
  if (amount <= 0) return 'The budget has to be more than 0.'
  if (ceilingUsd !== null && amount > ceilingUsd)
    return `Your admin allows at most ${usd(ceilingUsd)}. Ask an admin to raise the ceiling, or pick a smaller amount.`
  return undefined
}

export function answerHint(
  answerMaxUsd: number | null | undefined,
  model?: string | null,
): string | null {
  if (answerMaxUsd == null || answerMaxUsd <= 0) return null
  return `One answer from ${model || 'its model'} can cost up to ${usd(answerMaxUsd)}; a smaller budget can cut that answer short.`
}

export function stepScopeNotes(input: {
  amount: number | null
  workflowUsd: number | null
  agentUsd: number | null
}): string[] {
  const notes: string[] = []
  const { amount } = input
  if (amount === null) return notes
  if (input.workflowUsd !== null && amount > input.workflowUsd)
    notes.push(
      `The workflow's budget per run rises to ${usd(amount)} too, because one step may not cost more than a whole run.`,
    )
  if (input.agentUsd !== null && input.agentUsd < amount)
    notes.push(
      `The agent's run budget of ${usd(input.agentUsd)} is lower, so the step still stops at ${usd(input.agentUsd)} until you raise that too.`,
    )
  return notes
}

export function agentScopeNotes(input: {
  amount: number | null
  stepUsd: number | null
  stepDefaultUsd: number | null
  workflowUsd: number | null
}): string[] {
  const { amount, workflowUsd } = input
  if (amount === null || workflowUsd === null || input.stepUsd !== null) return []
  const bound = input.stepDefaultUsd !== null ? Math.min(amount, input.stepDefaultUsd) : amount
  if (bound <= workflowUsd) return []
  return [
    `This step has no budget of its own, so it would be bound by ${usd(bound)}, more than the workflow's budget of ${usd(workflowUsd)} a run, and it could not start. Give it its own budget with Only this step, or raise the workflow's budget.`,
  ]
}

export function stepScopeOps(
  stepName: string,
  amount: number,
  workflowUsd: number | null,
): { op: 'set'; step: string | null; field: string; value: number }[] {
  const ops: { op: 'set'; step: string | null; field: string; value: number }[] = [
    { op: 'set', step: stepName, field: 'budget.usd', value: amount },
  ]
  if (workflowUsd !== null && amount > workflowUsd)
    ops.push({ op: 'set', step: null, field: 'budget.usd', value: amount })
  return ops
}

export function stepSaveLabel(nextVersion: number, activates: boolean): string {
  return activates ? `Save version ${nextVersion} and activate` : `Save version ${nextVersion}`
}

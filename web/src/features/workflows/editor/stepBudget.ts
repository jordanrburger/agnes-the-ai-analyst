import type { ApiClient } from '../../../api/client'
import { unwrap } from '../../../api/errors'
import { formatAmountInput } from '../../../patterns/numberFormat'
import { usd } from '../../budget/raiseBudget'
import { isObj, str, type Obj } from '../present'
import type { Definition } from '../types'

export const AGENT_ANSWERS_KEY = ['workflows', 'editor', 'agent-answers'] as const

const BINDING_REF = /^\$bindings\.([a-z][a-z0-9_]*)$/

export interface AgentAnswer {
  usd: number
  model: string | null
}

export async function agentAnswerCosts(api: ApiClient): Promise<Map<string, AgentAnswer>> {
  const body: unknown = await unwrap(
    api.GET('/api/v1/agents', { params: { query: { runnable: true, view: 'picker' } } }),
  )
  const rows = (isObj(body) && Array.isArray(body.data) ? body.data : []).filter(isObj)
  const out = new Map<string, AgentAnswer>()
  for (const row of rows) {
    const slug = str(row.slug)
    const cost = row.answer_max_usd
    if (typeof cost !== 'number' || !Number.isFinite(cost)) continue
    const answer = { usd: cost, model: str(row.answer_model) || null }
    if (slug) out.set(slug, answer)
    if (row.mine === true && str(row.id)) out.set(str(row.id), answer)
  }
  return out
}

export function stepAgentSlug(body: Obj, definition: Definition): string | null {
  const reference = str(body.agent)
  const bound = BINDING_REF.exec(reference)
  if (!bound) return reference || null
  const bindings = isObj(definition.bindings) ? definition.bindings : {}
  const entry = bindings[bound[1]!]
  return isObj(entry) ? str(entry.agent) || null : null
}

function amountOf(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) && value > 0 ? value : null
}

export function runBudgetOf(definition: Definition): number | null {
  return amountOf(isObj(definition.budget) ? definition.budget.usd : undefined)
}

export interface StepBudgetContext {
  runUsd: number | null
  defaultUsd: number | null
  answer: AgentAnswer | undefined
}

export interface StepBudgetStatus {
  placeholder: string
  beside: string
  warning: string | null
}

const NO_RUN_BUDGET = 'The workflow has no budget per run'

function emptyWords(defaultUsd: number | null, runUsd: number | null): string {
  if (runUsd !== null && (defaultUsd === null || runUsd < defaultUsd))
    return `Not set, so the workflow's ${usd(runUsd)} a run applies`
  if (defaultUsd === null) return `Not set. ${NO_RUN_BUDGET}`
  return runUsd !== null
    ? `Not set, so ${usd(defaultUsd)} applies, of the workflow's ${usd(runUsd)} a run`
    : `Not set, so ${usd(defaultUsd)} applies. ${NO_RUN_BUDGET}`
}

export function stepBudgetStatus(own: number | null, context: StepBudgetContext): StepBudgetStatus {
  const { runUsd, defaultUsd, answer } = context
  const applies = own ?? defaultUsd
  const bound =
    applies !== null && runUsd !== null ? Math.min(applies, runUsd) : (applies ?? runUsd)
  const beside =
    own === null
      ? emptyWords(defaultUsd, runUsd)
      : runUsd !== null
        ? `of the workflow's ${usd(runUsd)} a run`
        : NO_RUN_BUDGET
  const warning =
    answer && bound !== null && answer.usd > bound
      ? `One answer from ${answer.model ?? "its agent's model"} can cost up to ${usd(answer.usd)}. The step stops when it reaches this amount.`
      : null
  return { placeholder: bound !== null ? formatAmountInput(bound) : '', beside, warning }
}

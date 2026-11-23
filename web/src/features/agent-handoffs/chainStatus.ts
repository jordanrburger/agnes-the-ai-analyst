import type { AgentStep, AgentStepState } from '../../patterns'
import { FINISHED_WORD, STATUS_WORDS, type StatusTone } from '../../patterns/statusWords'

export interface ChainMark {
  tone: StatusTone
  label?: string
}

const MARKS: Record<string, ChainMark> = {
  working: { tone: 'running' },
  queued: { tone: 'running', label: 'Queued' },
  retrying: { tone: 'running' },
  waiting_for_permission: { tone: 'needs-you' },
  waiting: { tone: 'waiting' },
  done: { tone: 'found', label: FINISHED_WORD },
  failed: { tone: 'failed' },
  denied: { tone: 'stopped' },
  stopped: { tone: 'stopped' },
}

export const chainMark = (status: string): ChainMark => MARKS[status] ?? { tone: 'stopped' }

export const agentHref = (agentId: string) => `/agents?open=${encodeURIComponent(agentId)}`

export const permissionQuestion = (fromAgent: string, toAgent: string) =>
  `Allow ${fromAgent} to hand work to ${toAgent}?`

export const permissionOutcome = (state: string, fromAgent: string, toAgent: string) => {
  if (state === 'awaiting_permission') return permissionQuestion(fromAgent, toAgent)
  if (state === 'denied') return `You didn’t allow ${fromAgent} to hand work to ${toAgent}.`
  if (state === 'cancelled') return `${fromAgent} → ${toAgent} was stopped before you decided.`
  return `You allowed ${fromAgent} to hand work to ${toAgent}.`
}

export const SETTLED_CHAIN: ReadonlySet<string> = new Set(['done', 'failed', 'denied', 'stopped'])

export const chainWord = (status: string): string => {
  const mark = chainMark(status)
  return mark.label ?? STATUS_WORDS[mark.tone]
}

const STEP_STATE: Readonly<Record<string, AgentStepState>> = {
  working: 'current',
  retrying: 'current',
  queued: 'current',
  waiting: 'current',
  done: 'done',
  failed: 'failed',
  denied: 'stopped',
  stopped: 'stopped',
  waiting_for_permission: 'next',
}

export interface ChainStepState {
  to_agent_id?: string | null
  status: string
}

export const chainSteps = (
  agents: readonly { id: string; name: string; openable: boolean }[],
  status: string,
  steps: readonly ChainStepState[],
): AgentStep[] => {
  const byAgent = new Map(steps.map((step) => [step.to_agent_id ?? '', step.status]))
  const asking = new Set(
    steps
      .filter((step) => step.status === 'waiting_for_permission')
      .map((step) => step.to_agent_id),
  )
  const handed = steps.length > 0 && steps.every((step) => step.status === 'done')
  return agents.map((agent, index) => {
    const own = byAgent.get(agent.id)
    const next = agents[index + 1]
    const waitsForYou = next !== undefined && asking.has(next.id)
    const state: AgentStepState = waitsForYou
      ? 'waiting'
      : own !== undefined
        ? (STEP_STATE[own] ?? 'idle')
        : index === 0 && status === 'done'
          ? 'done'
          : index === 0 && handed && !SETTLED_CHAIN.has(status)
            ? 'current'
            : 'idle'
    const caption = waitsForYou
      ? STATUS_WORDS['needs-you']
      : state === 'current' || state === 'failed' || state === 'stopped'
        ? chainWord(own ?? status)
        : undefined
    return {
      id: agent.id,
      name: agent.name,
      href: agent.openable ? agentHref(agent.id) : undefined,
      state,
      caption,
    }
  })
}

import type { AgentStep, AgentStepState } from '../../patterns'
import { FINISHED_WORD, type StatusTone } from '../../patterns/statusWords'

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

const LAST_STEP: Readonly<Record<string, { state: AgentStepState; caption: string }>> = {
  working: { state: 'current', caption: 'Working on it' },
  retrying: { state: 'current', caption: 'Trying again' },
  queued: { state: 'current', caption: 'Queued' },
  waiting: { state: 'current', caption: 'Waiting' },
  waiting_for_permission: { state: 'waiting', caption: 'Waiting for your OK' },
  done: { state: 'done', caption: FINISHED_WORD },
  failed: { state: 'failed', caption: 'Failed' },
  denied: { state: 'stopped', caption: 'Not allowed' },
  stopped: { state: 'stopped', caption: 'Stopped' },
}

export const SETTLED_CHAIN: ReadonlySet<string> = new Set(['done', 'failed', 'denied', 'stopped'])

export const chainSteps = (
  agents: readonly { id: string; name: string; openable: boolean }[],
  status: string,
): AgentStep[] =>
  agents.map((agent, index) => {
    const last = index === agents.length - 1
    const asking = status === 'waiting_for_permission'
    const step = last
      ? asking
        ? { state: 'next' as const, caption: 'Not started' }
        : (LAST_STEP[status] ?? LAST_STEP.stopped)
      : asking && index === agents.length - 2
        ? LAST_STEP.waiting_for_permission
        : undefined
    return {
      id: agent.id,
      name: agent.name,
      href: agent.openable ? agentHref(agent.id) : undefined,
      state: step?.state ?? 'done',
      caption: step?.caption,
    }
  })

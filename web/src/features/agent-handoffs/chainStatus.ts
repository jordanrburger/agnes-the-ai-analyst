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
  `Allow ${fromAgent} to message ${toAgent}?`

export const permissionOutcome = (state: string, fromAgent: string, toAgent: string) => {
  if (state === 'awaiting_permission') return permissionQuestion(fromAgent, toAgent)
  if (state === 'denied') return `You did not allow ${fromAgent} to message ${toAgent}.`
  if (state === 'cancelled') return `${fromAgent} → ${toAgent} was stopped before you decided.`
  return `${fromAgent} may message ${toAgent}.`
}

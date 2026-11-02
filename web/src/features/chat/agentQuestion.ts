import type { AgentQuestion } from './model'

export const AGENT_QUESTION_MAX = 4000

export const agentQuestionStatus = (q: AgentQuestion): string => {
  if (q.exchange && q.state === 'open') return q.exchange.labels.card_status
  if (q.exchange && q.state === 'answered') return q.exchange.labels.card_answered
  if (q.for_owner && q.state === 'open')
    return 'Waiting for you. Answer here or just tell me in this chat.'
  if (q.for_owner && q.state === 'answered') return 'You answered.'
  if (q.state === 'open')
    return q.paused
      ? 'Waiting for your answer. The agent is paused, so the time you have is on hold.'
      : 'Waiting for your answer. It is shared with the owner of this agent.'
  if (q.state === 'answered')
    return 'You answered. Your answer was shared with the owner of this agent.'
  if (q.state === 'expired')
    return q.answered_late
      ? 'This question expired. Your late answer was shared with the owner; the task was not reopened.'
      : 'This question expired. You can still answer: the owner will see it, but the task is not reopened.'
  return 'This question was withdrawn.'
}

export const canAnswer = (q: AgentQuestion) =>
  q.state === 'open' || (q.state === 'expired' && !q.answered_late)

export const agentQuestionError = (code: string, status: number) => {
  if (code === 'answer_required') return 'Write your answer first.'
  if (code === 'answer_too_long') return 'That answer is too long. Shorten it.'
  if (status === 404 || code === 'question_not_found')
    return 'That question is no longer available.'
  return 'Something went wrong. Try again.'
}

export const afterAnswer = (
  q: AgentQuestion,
  outcome: { status: string; reason?: string | null },
): AgentQuestion => {
  if (outcome.status === 'late')
    return { ...q, state: 'expired', answered_late: true, answered: true }
  if (outcome.reason === 'question_cancelled') return { ...q, state: 'cancelled' }
  return { ...q, state: 'answered', answered: true }
}

import type { ApiClient } from '../../api/client'
import { ApiError, errorCode, irreversible, unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type QuestionAsk = components['schemas']['QuestionAskOut']
export type QuestionAskPassed = components['schemas']['QuestionAskPassedOut']

export const ASK_KEYS = {
  ask: (askId: string) => ['question-ask', askId] as const,
}

export const questionAskApi = (api: ApiClient) => ({
  get: (askId: string): Promise<QuestionAsk> =>
    unwrap(api.GET('/api/memory/question-asks/{ask_id}', { params: { path: { ask_id: askId } } })),
  answer: (askId: string, answer: string, mergeQuestionIds: string[]): Promise<QuestionAsk> =>
    unwrap(
      api.POST('/api/memory/question-asks/{ask_id}/answer', {
        params: { path: { ask_id: askId } },
        body: { answer, merge_question_ids: mergeQuestionIds },
      }),
    ),
  notMe: (askId: string): Promise<QuestionAsk> =>
    unwrap(
      api.POST('/api/memory/question-asks/{ask_id}/not-me', {
        params: { path: { ask_id: askId } },
      }),
    ),
  askOwners: (askId: string, reason: string): Promise<QuestionAskPassed> =>
    unwrap(
      api.POST('/api/memory/question-asks/{ask_id}/decision-owners', {
        params: { path: { ask_id: askId } },
        body: { reason },
      }),
    ),
  dismiss: (askId: string): Promise<QuestionAsk> =>
    irreversible(
      api.POST('/api/memory/question-asks/{ask_id}/dismissal', {
        params: { path: { ask_id: askId } },
        body: {},
      }),
    ),
})

export const SETTLED_TEXT: Record<string, string> = {
  answered: 'You answered this question. Your answer is checked before it reaches anyone else.',
  not_me: 'You passed this question on. The next person likely to know is asked.',
  dismissed: 'You dismissed this question.',
  expired: 'This ask has closed: it waited a week, or someone else settled the question.',
  escalated:
    'You asked the people who decide for this domain to decide this question. They see it first in their decision requests.',
}

const ERROR_TEXT: Record<string, string> = {
  ask_settled: 'This question was already settled. Reload the inbox to see what happened.',
  question_decided:
    'Someone already answered or dismissed this question. Reload the inbox to see it.',
  not_a_suggested_merge:
    'One of the marked questions is no longer worded like this one. Reload and mark them again.',
  answer_too_long: 'The answer is too long. Shorten it to 2,000 characters and send it again.',
  empty_answer: 'Type an answer before you send it.',
  not_a_curator: "Only an owner of this question's domain can ask the people who decide for it.",
  reason_required:
    'Say why the people who decide for the domain should decide it, then send it again.',
  reason_too_long: 'The reason is too long. Shorten it to 280 characters and send it again.',
  request_routed_elsewhere:
    'This question already waits for a decision in another area. Ask an admin to move it there.',
}

export function askErrorText(error: unknown): string {
  const code = error instanceof ApiError ? (errorCode(error.detail) ?? error.code) : undefined
  return (code && ERROR_TEXT[code]) || 'That did not go through. Try again in a moment.'
}

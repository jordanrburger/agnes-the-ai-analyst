import type { ApiClient } from '../../api/client'
import { ApiError, errorCode, irreversible, unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type QuestionAsk = components['schemas']['QuestionAskOut']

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
}

const ERROR_TEXT: Record<string, string> = {
  ask_settled: 'This question was already settled. Reload the inbox to see what happened.',
  question_decided:
    'Someone already answered or dismissed this question. Reload the inbox to see it.',
  not_a_suggested_merge:
    'One of the marked questions is no longer worded like this one. Reload and mark them again.',
  answer_too_long: 'The answer is too long. Shorten it to 2,000 characters and send it again.',
  empty_answer: 'Type an answer before you send it.',
}

export function askErrorText(error: unknown): string {
  const code = error instanceof ApiError ? (errorCode(error.detail) ?? error.code) : undefined
  return (code && ERROR_TEXT[code]) || 'That did not go through. Try again in a moment.'
}

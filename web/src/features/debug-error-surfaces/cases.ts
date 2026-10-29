import { ApiError } from '../../api/errors'
import type { NoticeTone } from '../chat/model'

export const STREAM_CASES: readonly (readonly [kind: string, message: string])[] = [
  ['runner_exception', "Error code: 429 - {'error': {'message': 'rate_limit_error'}}"],
  [
    'runner_exception',
    '429 RESOURCE_EXHAUSTED: Quota exceeded for base model anthropic-claude-haiku-4-5',
  ],
  ['concurrency_cap', 'user someone@example.com has 3 active sessions; cap = 3'],
  ['budget_exhausted', '429'],
  ['rate_limit', 'Rate limit hit: 100 messages/hour.'],
  ['daily_budget', 'Daily spend cap of $20.00 reached.'],
  ['max_session_tokens', 'this conversation has spent its token budget'],
  ['server_restarting', 'gateway is restarting'],
  ['turn_idle_timeout', 'no output for 1800s'],
  ['subprocess_crashed', 'runner exited with signal 9'],
  ['engine_error', 'engine turn failed: boom'],
  ['rate_limited', "You're sending messages too quickly. Wait 18 seconds and try again."],
  ['run_budget_exhausted', 'This run reached its run budget.'],
  ['turn_paused', ''],
  ['engine_error', 'Unknown command: /a-skill-you-have-not-added'],
  ['not_configured', 'no chat provider is configured'],
]

export const UPLOAD_CASES: readonly (readonly [status: number, detail: unknown])[] = [
  [429, { kind: 'rate_limit' }],
  [429, { kind: 'concurrency_cap', hint: 'cap = 3' }],
  [429, { kind: 'concurrency_cap', open: 3, cap: 3 }],
  [429, { code: 'budget_exhausted' }],
  [403, { code: 'access_denied' }],
  [413, null],
  [415, null],
  [500, null],
  [400, 'The file has no header row.'],
  [400, { code: 'validation_failed' }],
]

export const TOAST_CASES: readonly (readonly [status: number, detail: unknown])[] = [
  [429, { kind: 'concurrency_cap' }],
  [429, { kind: 'rate_limit' }],
  [500, null],
]

export const ERROR_PAGE_CODES = [400, 403, 404, 405, 408, 413, 422, 429, 500, 502, 503, 504]

export const failure = (status: number, detail: unknown) =>
  new ApiError(`HTTP ${status}`, status, [], detail ?? undefined)

export const describe = (status: number, detail: unknown) =>
  `${status} — detail: ${detail == null ? '(no body)' : JSON.stringify(detail)}`

export const TOAST_KIND: Record<NoticeTone, 'error' | 'warning' | 'info'> = {
  error: 'error',
  warn: 'warning',
  info: 'info',
}

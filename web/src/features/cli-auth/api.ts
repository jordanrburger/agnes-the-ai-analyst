import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'

export interface LoopbackRequest {
  port: number
  state: string
  code_challenge: string
  code_challenge_method: 'S256'
}

export type LoopbackParse =
  { kind: 'ready'; request: LoopbackRequest } | { kind: 'outdated-client' } | { kind: 'invalid' }

export function cliAuthApi(api: ApiClient) {
  return {
    authorize: (request: LoopbackRequest): Promise<{ redirect_url: string }> =>
      unwrap(api.POST('/cli/auth/start', { body: request })),
  }
}

export function parseLoopbackRequest(search: Record<string, unknown>): LoopbackParse {
  const port = Number(search.port)
  const state = search.state
  if (!Number.isInteger(port) || port < 1024 || port > 65535) return { kind: 'invalid' }
  if (typeof state !== 'string' || state.length < 16 || state.length > 256)
    return { kind: 'invalid' }
  if (!/^[\x20-\x7e]*$/.test(state)) return { kind: 'invalid' }
  const challenge = search.code_challenge
  if (challenge === undefined || challenge === '') return { kind: 'outdated-client' }
  if (typeof challenge !== 'string' || !/^[A-Za-z0-9_-]{43}$/.test(challenge)) {
    return { kind: 'invalid' }
  }
  if (search.code_challenge_method !== 'S256') return { kind: 'invalid' }
  return {
    kind: 'ready',
    request: { port, state, code_challenge: challenge, code_challenge_method: 'S256' },
  }
}

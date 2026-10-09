import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'

export interface LoopbackRequest {
  port: number
  state: string
}

export function cliAuthApi(api: ApiClient) {
  return {
    authorize: (request: LoopbackRequest): Promise<{ redirect_url: string }> =>
      unwrap(api.POST('/cli/auth/start', { body: request })),
  }
}

export function loopbackRequest(search: Record<string, unknown>): LoopbackRequest | null {
  const port = Number(search.port)
  const state = search.state
  if (!Number.isInteger(port) || port < 1024 || port > 65535) return null
  if (typeof state !== 'string' || state.length < 16 || state.length > 256) return null
  if (!/^[\x20-\x7e]*$/.test(state)) return null
  return { port, state }
}

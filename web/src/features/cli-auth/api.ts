import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'

export type LoopbackRequest = {
  state: string
  code_challenge: string
  code_challenge_method: 'S256'
} & (
  | { port: number; redirect?: undefined; elevate_minutes?: number }
  | { redirect: 'ios'; port?: undefined; elevate_minutes?: undefined }
)

const MIN_ELEVATE_MINUTES = 5
const MAX_ELEVATE_MINUTES = 1440

export type LoopbackParse =
  | { kind: 'ready'; request: LoopbackRequest }
  | { kind: 'outdated-client' }
  | { kind: 'invalid' }

export function cliAuthApi(api: ApiClient) {
  return {
    authorize: (request: LoopbackRequest): Promise<{ redirect_url: string }> =>
      unwrap(api.POST('/cli/auth/start', { body: request })),
  }
}

export function validateLoopbackSearch(raw: Record<string, unknown>) {
  const text = (value: unknown) => (typeof value === 'string' || value === undefined ? value : null)
  const numeric = (value: unknown) => (typeof value === 'number' ? value : text(value))
  return {
    port: numeric(raw.port),
    redirect: text(raw.redirect),
    state: text(raw.state),
    code_challenge: text(raw.code_challenge),
    code_challenge_method: text(raw.code_challenge_method),
    elevate: numeric(raw.elevate),
  }
}

export function parseLoopbackRequest(search: Record<string, unknown>): LoopbackParse {
  const state = search.state
  const hasPort = search.port !== undefined
  const hasRedirect = search.redirect !== undefined
  if (hasPort === hasRedirect) return { kind: 'invalid' }
  const port = Number(search.port)
  if (hasPort && (!Number.isInteger(port) || port < 1024 || port > 65535)) {
    return { kind: 'invalid' }
  }
  if (hasRedirect && search.redirect !== 'ios') return { kind: 'invalid' }
  if (typeof state !== 'string' || state.length < 16 || state.length > 256)
    return { kind: 'invalid' }
  if (!/^[\x20-\x7e]*$/.test(state)) return { kind: 'invalid' }
  const challenge = search.code_challenge
  if (challenge === undefined || challenge === '') return { kind: 'outdated-client' }
  if (typeof challenge !== 'string' || !/^[A-Za-z0-9_-]{43}$/.test(challenge)) {
    return { kind: 'invalid' }
  }
  if (search.code_challenge_method !== 'S256') return { kind: 'invalid' }
  const base = { state, code_challenge: challenge, code_challenge_method: 'S256' as const }
  if (hasRedirect) {
    if (search.elevate !== undefined) return { kind: 'invalid' }
    return { kind: 'ready', request: { ...base, redirect: 'ios' } }
  }
  if (search.elevate === undefined) return { kind: 'ready', request: { ...base, port } }
  const minutes = Number(search.elevate)
  if (
    !Number.isInteger(minutes) ||
    minutes < MIN_ELEVATE_MINUTES ||
    minutes > MAX_ELEVATE_MINUTES
  ) {
    return { kind: 'invalid' }
  }
  return { kind: 'ready', request: { ...base, port, elevate_minutes: minutes } }
}

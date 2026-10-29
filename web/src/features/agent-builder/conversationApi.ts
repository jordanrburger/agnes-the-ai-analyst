import type { ApiClient } from '../../api/client'
import type { components } from '../../api/schema'
import { browserSocket, chatApi } from '../chat/api'
import { formBody } from '../store-upload/api'
import { SessionRefused, type EngineDeps } from './builderEngine'
import { IMAGE_UPLOAD_TIMEOUT_MS } from './attachments'
import { MAX_MSG_CHARS, trimHistory } from './conversation'

export type TurnRequest = components['schemas']['BuilderTurnRequest']
export type TurnReply = components['schemas']['AgentBuilderTurnOut']
export type EngineReplyRequest = components['schemas']['EngineReplyRequest']
export type PluginCandidate = components['schemas']['PluginCandidate']

export const TURN_TIMEOUT_MS = 60000
export const RESTORE_WINDOW = 2000
export const RESTORE_MAX_PAGES = 200

export class TurnError extends Error {
  constructor(
    readonly kind: string,
    message: string,
  ) {
    super(message)
    this.name = 'TurnError'
  }
}

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const text = (value: unknown): string => (typeof value === 'string' ? value : '')

function detailOf(error: unknown): unknown {
  return isRecord(error) ? error.detail : undefined
}

export function turnFailure(status: number, error: unknown): TurnError {
  const detail = detailOf(error)
  if (status === 422 || Array.isArray(detail))
    return new TurnError(
      'too_long',
      'This conversation carries more text than one turn can send. Shorten your last message, or start a fresh one — the configuration keeps your work.',
    )
  const d = isRecord(detail) ? detail : {}
  const kind = text(d.kind)
  if (kind === 'builder_llm_unavailable')
    return new TurnError(
      'llm_unavailable',
      text(d.hint) || 'No AI credential is configured on this instance.',
    )
  return new TurnError(
    kind || 'http',
    text(d.hint) ||
      text(d.message) ||
      `The assistant could not answer (the server said ${status}${kind ? `, ${kind}` : ''}). Your message is still here — try again, or fill the configuration on the right by hand.`,
  )
}

export interface TurnHandle {
  promise: Promise<TurnReply>
  stop: () => void
}

export function startTurn(api: ApiClient, agentId: string, body: TurnRequest): TurnHandle {
  const length = Array.from(body.message).length
  if (length > MAX_MSG_CHARS) {
    const refused = new TurnError(
      'too_long',
      `That message is ${length} characters and the limit is ${MAX_MSG_CHARS}. Shorten it, or put the long part in the configuration on the right.`,
    )
    return { promise: Promise.reject(refused), stop: () => {} }
  }
  const controller = new AbortController()
  let timedOut = false
  let stopped = false
  const timer = setTimeout(() => {
    timedOut = true
    controller.abort()
  }, TURN_TIMEOUT_MS)
  const run = async (): Promise<TurnReply> => {
    let result
    try {
      result = await api.POST('/api/agents/{agent_id}/builder/turn', {
        params: { path: { agent_id: agentId } },
        body: { ...body, history: trimHistory(body.history ?? []) },
        signal: controller.signal,
      })
    } catch (failure: unknown) {
      if (timedOut)
        throw new TurnError(
          'timeout',
          `That turn took longer than ${Math.round(TURN_TIMEOUT_MS / 1000)} seconds and was given up on. Try again.`,
        )
      if (stopped) throw new TurnError('stopped', 'Stopped. Nothing was changed.')
      if (failure instanceof TypeError)
        throw new TurnError(
          'offline',
          'Could not reach the server. Nothing was sent, and your message is still here — try again.',
        )
      throw new TurnError(
        'http',
        'Something went wrong reading the answer. Your message is still here — try again, or fill the configuration on the right by hand.',
      )
    }
    const { data, error, response } = result
    if (!response.ok || data === undefined) throw turnFailure(response.status, error)
    return data
  }
  return {
    promise: run().finally(() => clearTimeout(timer)),
    stop: () => {
      stopped = true
      controller.abort()
    },
  }
}

export async function engineReply(
  api: ApiClient,
  agentId: string,
  body: EngineReplyRequest,
): Promise<TurnReply> {
  const { data, response, error } = await api.POST('/api/agents/{agent_id}/builder/engine-reply', {
    params: { path: { agent_id: agentId } },
    body,
  })
  if (!response.ok || data === undefined) {
    const detail = detailOf(error)
    const kind = isRecord(detail) ? text(detail.kind) : ''
    throw new Error(`engine-reply ${response.status}${kind ? ` ${kind}` : ''}`)
  }
  return data
}

export interface RestoredMessage {
  role: string
  content: string
}

export async function builderConversation(
  api: ApiClient,
  agentId: string,
): Promise<{ sessionId: string; messages: RestoredMessage[] } | null> {
  const { data, response } = await api.GET('/api/chat/sessions', {
    params: { query: { profile: 'agent-builder', subject: agentId } },
  })
  if (!response.ok || data === undefined) return null
  const rows = Array.isArray(data) ? data : data.sessions
  const first = rows[0]
  if (!first) return null
  const chat = chatApi(api)
  let kept: RestoredMessage[] = []
  let cursor: string | null = null
  for (let page = 0; page <= RESTORE_MAX_PAGES; page++) {
    const batch = await chat.forward(first.id, cursor)
    kept = [
      ...kept,
      ...batch.messages.map((message) => ({ role: message.role, content: message.content ?? '' })),
    ].slice(-RESTORE_WINDOW)
    if (!batch.nextCursor || batch.messages.length === 0) break
    cursor = batch.nextCursor
  }
  return { sessionId: first.id, messages: kept }
}

export interface ImageUpload {
  path: string
  warning: string | null
}

export async function uploadImage(
  api: ApiClient,
  sessionId: string,
  file: Blob,
  name: string,
): Promise<ImageUpload> {
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), IMAGE_UPLOAD_TIMEOUT_MS)
  try {
    const { data, error, response } = await api.POST('/api/chat/uploads', {
      body: { file: '', chat_id: sessionId, kind: 'image', register_as_table: false },
      bodySerializer: () => formBody({ file: new File([file], name), kind: 'image', chat_id: sessionId }),
      signal: controller.signal,
    })
    if (!response.ok || data === undefined) {
      const detail = detailOf(error)
      throw new Error(
        typeof detail === 'string'
          ? detail
          : response.status === 413
            ? 'The image is too large to attach.'
            : `The image could not be uploaded (HTTP ${response.status}).`,
      )
    }
    return {
      path: data.workspace_path || `uploads/${name}`,
      warning: data.delivery_warning ?? null,
    }
  } catch (failure: unknown) {
    if (controller.signal.aborted) throw new Error('Couldn’t attach the image. Try again.', { cause: failure })
    throw failure
  } finally {
    clearTimeout(timer)
  }
}

const submitId = () =>
  `bp-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`

export function engineDeps(api: ApiClient): EngineDeps {
  const chat = chatApi(api)
  return {
    createSession: async (body) => {
      const { data, error, response } = await api.POST('/api/chat/sessions', { body })
      if (!response.ok || data === undefined) {
        const detail = detailOf(error)
        const d = isRecord(detail) ? detail : {}
        throw new SessionRefused(response.status, text(d.kind) || text(d.error), text(d.hint), {
          open: d.open,
          cap: d.cap,
        })
      }
      return { id: data.id, ws_url: data.ws_url }
    },
    ticket: async (sessionId) => (await chat.ticket(sessionId)).wsUrl,
    archive: (sessionId) => {
      void api.DELETE('/api/chat/sessions/{chat_id}', {
        params: { path: { chat_id: sessionId } },
        keepalive: true,
      })
    },
    openSocket: browserSocket,
    onPageHide: (listener) => window.addEventListener('pagehide', listener),
    submitId,
  }
}

export type MarketplaceItem = components['schemas']['MarketplaceItem']

export async function marketplacePlugins(api: ApiClient): Promise<MarketplaceItem[]> {
  const pull = async (tab: 'curated' | 'flea') => {
    const { data, response } = await api.GET('/api/marketplace/items', {
      params: { query: { tab, page_size: 100 } },
    })
    return response.ok && data ? data.items : null
  }
  const [curated, flea] = await Promise.all([pull('curated'), pull('flea')])
  const seen = new Set<string>()
  return [...(curated ?? []), ...(flea ?? [])]
    .filter((item) => {
      if (!item.id || seen.has(item.id)) return false
      seen.add(item.id)
      return true
    })
    .sort(
      (a, b) =>
        Number(b.installed) - Number(a.installed) || (a.name || '').localeCompare(b.name || ''),
    )
}

export const pluginCandidates = (items: readonly MarketplaceItem[]): PluginCandidate[] =>
  items.slice(0, 60).map((item) => ({
    id: item.id,
    name: item.name || '',
    description: (item.description || '').slice(0, 400),
  }))

export interface TemplateScheduleRequest {
  name: string
  cadence: string
  prompt: string
  timezone: string
}

export async function createTemplateSchedule(
  api: ApiClient,
  slug: string,
  request: TemplateScheduleRequest,
): Promise<void> {
  const { response, error } = await api.POST('/api/v1/agents/{slug}/schedules', {
    params: { path: { slug } },
    body: {
      name: request.name,
      schedule: request.cadence,
      prompt: request.prompt || 'Run your usual check and report what you find.',
      enabled: true,
      ...(request.timezone ? { timezone: request.timezone } : {}),
    },
  })
  if (!response.ok) {
    const detail = detailOf(error)
    const d = isRecord(detail) ? detail : {}
    throw new Error(text(d.message) || text(detail) || `HTTP ${response.status}`)
  }
}

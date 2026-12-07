import { userJustActed } from './activity'
import type { Marks } from './marks'
import { word } from './words'

export interface RecordedAnswer {
  method: string
  path: string
  query: string
  body: string
  status: number
  type: string
  text?: string
  base64?: string
}

export interface RecordedPage {
  path: string
  title: string
}

export interface Recording {
  version: 1
  start: string
  recordedAt: string
  branch: string
  commit: string
  pages: RecordedPage[]
  redirects: Record<string, string>
  details?: string[]
  answers: RecordedAnswer[]
}

export interface Replay {
  answer: (method: string, url: string, body: string) => Promise<Response>
  dataUrl: (pathAndQuery: string) => string | null
  simulatedWithin: (ms: number) => boolean
}

const READS = new Set(['GET', 'HEAD', 'OPTIONS'])
const BACKGROUND_WRITES = ['/api/telemetry/', '/api/me/home-events']
const NO_BODY = new Set([101, 204, 205, 304])

export const sortedQuery = (search: string) => {
  const params = [...new URLSearchParams(search).entries()]
  params.sort(([a, x], [b, y]) => (a === b ? x.localeCompare(y) : a.localeCompare(b)))
  return new URLSearchParams(params).toString()
}

const CACHE_KEYS = new Set(['v', '_', 't', 'ts'])

const resultParams = (search: string) =>
  [...new URLSearchParams(search).entries()].filter(([key]) => !CACHE_KEYS.has(key))

const resultQuery = (search: string) =>
  sortedQuery(new URLSearchParams(resultParams(search)).toString())

const closest = (recorded: RecordedAnswer[], search: string) => {
  const asked = new Set(resultParams(search).map(([key, value]) => `${key}=${value}`))
  const shared = (answer: RecordedAnswer) =>
    resultParams(answer.query).filter(([key, value]) => asked.has(`${key}=${value}`)).length
  return recorded.reduce<RecordedAnswer | undefined>(
    (best, answer) => (!best || shared(answer) > shared(best) ? answer : best),
    undefined,
  )
}

const canonical = (value: unknown): unknown => {
  if (Array.isArray(value)) return value.map(canonical)
  if (value && typeof value === 'object')
    return Object.fromEntries(
      Object.entries(value)
        .sort(([a], [b]) => a.localeCompare(b))
        .map(([key, item]) => [key, canonical(item)]),
    )
  return value
}

export const bodyKey = (body: string) => {
  try {
    return JSON.stringify(canonical(JSON.parse(body)))
  } catch {
    return body
  }
}

const bytes = (base64: string) => Uint8Array.from(atob(base64), (char) => char.charCodeAt(0))

const toResponse = (answer: RecordedAnswer) => {
  const body = NO_BODY.has(answer.status)
    ? null
    : answer.base64 !== undefined
      ? bytes(answer.base64)
      : (answer.text ?? '')
  return new Response(body, {
    status: answer.status,
    headers: { 'content-type': answer.type, 'x-agnes-prototype': 'recorded' },
  })
}

const explain = (status: number, mark: string, detail: string) =>
  new Response(JSON.stringify({ detail }), {
    status,
    headers: { 'content-type': 'application/json', 'x-agnes-prototype': mark },
  })

const simulatedSuccess = () =>
  new Response('{}', {
    status: 200,
    headers: { 'content-type': 'application/json', 'x-agnes-prototype': 'simulated' },
  })

const CHAT_TICKET = /^\/api\/chat\/sessions\/([^/]+)\/ticket$/

const simulatedChatTicket = (session: string) =>
  new Response(
    JSON.stringify({
      id: session,
      ws_ticket: 'prototype',
      ws_url: `/api/chat/sessions/${encodeURIComponent(session)}/stream`,
      turn_in_flight: false,
    }),
    {
      status: 201,
      headers: { 'content-type': 'application/json', 'x-agnes-prototype': 'simulated' },
    },
  )

export const createReplay = (recording: Recording, marks: Marks, onMissing: () => void): Replay => {
  const exact = new Map<string, RecordedAnswer>()
  const byPath = new Map<string, RecordedAnswer[]>()
  let lastSimulated = 0
  for (const answer of recording.answers) {
    const body = READS.has(answer.method) ? '' : bodyKey(answer.body)
    exact.set(`${answer.method} ${answer.path}?${sortedQuery(answer.query)} ${body}`, answer)
    if (READS.has(answer.method)) {
      const key = `${answer.method} ${answer.path}`
      byPath.set(key, [...(byPath.get(key) ?? []), answer])
    }
  }

  const otherRead = (method: string, url: URL) => {
    const recorded = byPath.get(`${method} ${url.pathname}`) ?? []
    const asked = resultQuery(url.search)
    const same = recorded.find((answer) => resultQuery(answer.query) === asked)
    if (same || userJustActed()) return same
    return closest(recorded, url.search)
  }

  const find = (method: string, url: URL, body: string) => {
    const read = READS.has(method)
    const key = `${method} ${url.pathname}?${sortedQuery(url.search)} ${read ? '' : bodyKey(body)}`
    return exact.get(key) ?? (read ? otherRead(method, url) : undefined)
  }

  const answer = async (method: string, href: string, body: string) => {
    const url = new URL(href, document.baseURI)
    const upper = method.toUpperCase()
    if (url.host !== location.host) {
      marks.add('not-recorded', 'mark.other-sites', {
        detail: url.host,
      })
      return explain(502, 'not-recorded', word('reply.other-sites'))
    }
    const recorded = find(upper, url, body)
    if (!READS.has(upper) && !BACKGROUND_WRITES.some((prefix) => url.pathname.startsWith(prefix)))
      lastSimulated = Date.now()
    const quiet =
      !userJustActed() || BACKGROUND_WRITES.some((prefix) => url.pathname.startsWith(prefix))
    if (recorded) {
      if (!READS.has(upper))
        marks.add('simulated', 'mark.answered', {
          quiet,
          detail: `${upper} ${url.pathname}`,
        })
      return toResponse(recorded)
    }
    if (READS.has(upper)) {
      marks.add('not-recorded', 'mark.part-missing', {
        quiet,
        detail: url.pathname,
      })
      if (!quiet) onMissing()
      return explain(404, 'not-recorded', word('reply.not-recorded', { path: url.pathname }))
    }
    const ticket = CHAT_TICKET.exec(url.pathname)
    marks.add('simulated', 'mark.live-server', {
      quiet: quiet || ticket !== null,
      detail: `${upper} ${url.pathname}`,
    })
    return ticket ? simulatedChatTicket(decodeURIComponent(ticket[1] ?? '')) : simulatedSuccess()
  }

  const dataUrl = (pathAndQuery: string) => {
    const url = new URL(pathAndQuery, document.baseURI)
    const recorded = find('GET', url, '')
    if (!recorded || recorded.base64 === undefined) return null
    return `data:${recorded.type};base64,${recorded.base64}`
  }

  const simulatedWithin = (ms: number) => Date.now() - lastSimulated < ms

  return { answer, dataUrl, simulatedWithin }
}

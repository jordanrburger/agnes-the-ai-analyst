import { userJustActed } from './activity'
import type { Marks } from './marks'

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

export const createReplay = (recording: Recording, marks: Marks, onMissing: () => void): Replay => {
  const exact = new Map<string, RecordedAnswer>()
  const byPath = new Map<string, RecordedAnswer>()
  let lastSimulated = 0
  for (const answer of recording.answers) {
    const body = READS.has(answer.method) ? '' : bodyKey(answer.body)
    exact.set(`${answer.method} ${answer.path}?${sortedQuery(answer.query)} ${body}`, answer)
    if (READS.has(answer.method) && !byPath.has(`${answer.method} ${answer.path}`))
      byPath.set(`${answer.method} ${answer.path}`, answer)
  }

  const find = (method: string, url: URL, body: string) => {
    const read = READS.has(method)
    const key = `${method} ${url.pathname}?${sortedQuery(url.search)} ${read ? '' : bodyKey(body)}`
    return exact.get(key) ?? (read ? byPath.get(`${method} ${url.pathname}`) : undefined)
  }

  const answer = async (method: string, href: string, body: string) => {
    const url = new URL(href, document.baseURI)
    const upper = method.toUpperCase()
    if (url.host !== location.host) {
      marks.add('not-recorded', 'other sites cannot be reached from the prototype', {
        detail: url.host,
      })
      return explain(502, 'not-recorded', 'This prototype cannot reach other sites.')
    }
    const recorded = find(upper, url, body)
    if (!READS.has(upper) && !BACKGROUND_WRITES.some((prefix) => url.pathname.startsWith(prefix)))
      lastSimulated = Date.now()
    const quiet =
      !userJustActed() || BACKGROUND_WRITES.some((prefix) => url.pathname.startsWith(prefix))
    if (recorded) {
      if (!READS.has(upper))
        marks.add('simulated', 'answered from the recording; nothing was saved', {
          quiet: true,
          detail: `${upper} ${url.pathname}`,
        })
      return toResponse(recorded)
    }
    if (READS.has(upper)) {
      marks.add('not-recorded', 'this part was not recorded, so it shows no data', {
        quiet,
        detail: url.pathname,
      })
      if (!quiet) onMissing()
      return explain(404, 'not-recorded', `Not recorded in this prototype: ${url.pathname}`)
    }
    marks.add('simulated', 'this needs a live server, so nothing was sent or saved', {
      quiet,
      detail: `${upper} ${url.pathname}`,
    })
    return explain(501, 'simulated', 'Simulated in this prototype: nothing was saved.')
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

import type { ApiClient } from './api/client'
import { currentIdentity, responseMatchesIdentity } from './api/identityChange'
import { sessionFetch } from './api/sessionExpiry'

export interface EarlyFrame {
  artifact: string
  version: number
  lang: string | null
  identity: string
  src: string
  ticket: string
  hash: string
  at: number
  state: 'waiting' | 'claimed' | 'gone'
  iframe: HTMLIFrameElement | null
  loaded: boolean
  snapshot: { bridge: { ready: boolean } | null; ready: boolean; hint: string | null }
  stop: () => void
  dispose: () => void
}

interface ArtifactOpen {
  artifact: string
  identity: string
  url: string
  response: Promise<Response | null>
  reading: boolean
}

declare global {
  interface Window {
    __agnesArtifactOpen?: ArtifactOpen
    __agnesArtifactFrame?: EarlyFrame
  }
}

export function earlyFrame(): EarlyFrame | null {
  return (typeof window !== 'undefined' && window.__agnesArtifactFrame) || null
}

export function leaveEarlyFrame(pathname: string | null): void {
  const early = earlyFrame()
  if (early && pathname !== `/artifacts/${encodeURIComponent(early.artifact)}`) early.dispose()
}

type Answer = Promise<{ response: Response; data?: unknown; error?: unknown }>

const ANSWER_AGE_MS = 30_000
const REFUSED: ReadonlySet<number> = new Set([403, 404])
const answered = new WeakMap<
  ApiClient,
  { id: string; identity: string; at: number; answer: Answer }
>()

function takeFirstResponse(id: string): ((request: Request) => Promise<Response>) | undefined {
  const first = typeof window !== 'undefined' ? window.__agnesArtifactOpen : undefined
  if (!first || first.artifact !== id) return undefined
  delete window.__agnesArtifactOpen
  if (currentIdentity() !== first.identity) return undefined
  return async (request) => {
    if (request.url === first.url && !request.headers.has('Authorization')) {
      const response = await first.response
      if (
        response &&
        (responseMatchesIdentity(response, first.identity) ||
          (REFUSED.has(response.status) && currentIdentity() === first.identity))
      )
        return response
    }
    return sessionFetch(request)
  }
}

function readArtifact(api: ApiClient, id: string): Answer {
  return api.GET('/api/artifacts/{artifact_id}', {
    params: { path: { artifact_id: id }, query: { include: 'viewer' } },
    fetch: takeFirstResponse(id),
  })
}

export function readArtifactForGate(api: ApiClient, id: string): Answer {
  const answer = readArtifact(api, id)
  answered.set(api, { id, identity: currentIdentity(), at: Date.now(), answer })
  return answer
}

export async function readArtifactForViewer(api: ApiClient, id: string): Promise<Awaited<Answer>> {
  const gate = answered.get(api)
  answered.delete(api)
  if (
    gate?.id === id &&
    gate.identity === currentIdentity() &&
    Date.now() - gate.at < ANSWER_AGE_MS
  ) {
    const answer = await gate.answer.catch(() => null)
    if (answer && answer.response.status < 500 && gate.identity === currentIdentity()) return answer
  }
  return readArtifact(api, id)
}

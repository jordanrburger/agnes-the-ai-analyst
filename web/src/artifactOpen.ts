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
  contents: boolean
  last_read: { version: number; at: string } | null
  started: boolean
  at: number
  state: 'waiting' | 'claimed' | 'gone'
  iframe: HTMLIFrameElement | null
  loaded: boolean
  snapshot: {
    bridge: { ready: boolean } | null
    ready: boolean
    fallback: boolean
    hint: string | null
  }
  place: (slot: HTMLElement) => void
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

const ANSWER_AGE_MS = 5_000
interface Held {
  id: string
  identity: string
  settledAt: number | null
  answer: Answer
}

const answered = new WeakMap<ApiClient, Held>()

function takeFirstResponse(id: string): ((request: Request) => Promise<Response>) | undefined {
  const first = typeof window !== 'undefined' ? window.__agnesArtifactOpen : undefined
  if (!first || first.artifact !== id) return undefined
  delete window.__agnesArtifactOpen
  if (currentIdentity() !== first.identity) return undefined
  return async (request) => {
    if (request.url === first.url && !request.headers.has('Authorization')) {
      const response = await first.response
      if (response && responseMatchesIdentity(response, first.identity)) return response
    }
    return sessionFetch(request)
  }
}

export function readArtifact(api: ApiClient, id: string, viewer = true): Answer {
  return api.GET('/api/artifacts/{artifact_id}', {
    params: { path: { artifact_id: id }, query: viewer ? { include: 'viewer' } : {} },
    fetch: takeFirstResponse(id),
  })
}

export function dropGateAnswer(api: ApiClient): void {
  answered.delete(api)
}

export function readArtifactForGate(api: ApiClient, id: string, viewer: boolean): Answer {
  const answer = readArtifact(api, id, viewer)
  if (!viewer) return answer
  const held: Held = { id, identity: currentIdentity(), settledAt: null, answer }
  const settled = () => {
    held.settledAt = Date.now()
  }
  answer.then(settled, settled)
  answered.set(api, held)
  return answer
}

export async function readArtifactForViewer(api: ApiClient, id: string): Promise<Awaited<Answer>> {
  const gate = answered.get(api)
  answered.delete(api)
  if (
    gate?.id === id &&
    gate.identity === currentIdentity() &&
    (gate.settledAt === null || Date.now() - gate.settledAt < ANSWER_AGE_MS)
  ) {
    const answer = await gate.answer.catch(() => null)
    if (answer && answer.response.status < 500 && gate.identity === currentIdentity()) return answer
  }
  return readArtifact(api, id)
}

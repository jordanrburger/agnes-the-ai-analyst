import type { Middleware } from 'openapi-fetch'

export const VERSION_HEADER = 'X-Agnes-Latest-Version'
export const NOTICE_HEADER = 'X-Agnes-New-Version-Notice'

type Announce = () => void

const watch: {
  loaded: string | null
  announce: Announce | null
  announced: boolean
} = {
  loaded: null,
  announce: null,
  announced: false,
}

type Claim = () => boolean

const claims = new Set<Claim>()

export function claimNewVersion(claim: Claim): () => void {
  claims.add(claim)
  return () => {
    claims.delete(claim)
  }
}

export function watchNewVersion(loaded: string, announce: Announce): void {
  watch.loaded = loaded
  watch.announce = announce
  watch.announced = false
}

const sameOrigin = (response: Response) =>
  !response.url || new URL(response.url).origin === window.location.origin

export function noticeVersion(response: Response): void {
  if (!watch.announce || !watch.loaded || watch.announced || !sameOrigin(response)) return
  const live = response.headers.get(VERSION_HEADER)
  if (!live || live === watch.loaded || response.headers.get(NOTICE_HEADER) !== 'on') return
  watch.announced = true
  let claimed = false
  for (const claim of claims) if (claim()) claimed = true
  if (!claimed) watch.announce()
}

export const newVersion: Middleware = {
  onResponse: ({ response }) => {
    noticeVersion(response)
    return undefined
  },
}

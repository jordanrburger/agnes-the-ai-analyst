export interface EmbedRef {
  provider: string
  fields: Record<string, string>
}

type Parser = (host: string, segments: string[], query: string) => EmbedRef

const MAX_URL = 2048
const UNSAFE = /[^\x21-\x7e]|\\/
const ENCODED_SEPARATORS = /%2f|%5c/i
const URL_SPLIT = /^https:\/\/([^/?#]*)(\/[^?#]*)?(?:\?([^#]*))?(?:#(.*))?$/i

const ID_YOUTUBE = /^[A-Za-z0-9_-]{11}$/
const ID_VIMEO = /^[0-9]{1,12}$/
const HASH_VIMEO = /^[0-9a-f]{6,20}$/
const ID_LOOM = /^[0-9a-f]{32}$/
const SLUG_LOOM = /^(?:[A-Za-z0-9._~%-]{0,200}-)?([0-9a-f]{32})$/
const KEY_FIGMA = /^[A-Za-z0-9]{10,64}$/
const SLUG_FIGMA = /^[A-Za-z0-9._~%+-]{1,200}$/
const NODE_RAW = /^([0-9]{1,20})(?:-|:|%3[Aa])([0-9]{1,20})$/
const ID_GOOGLE = /^[A-Za-z0-9_-]{20,100}$/
const GID = /^[0-9]{1,12}$/
const RESOURCE_KEY = /^[A-Za-z0-9_-]{1,64}$/
const FIGMA_KINDS = new Map([
  ['file', 'design'],
  ['design', 'design'],
  ['proto', 'proto'],
  ['board', 'board'],
])

class Reject extends Error {}

function need(pattern: RegExp, value: string | null | undefined): string {
  if (typeof value !== 'string' || !pattern.test(value)) throw new Reject()
  return value
}

function decodeKey(name: string): string {
  return name.replace(/%([0-9a-fA-F]{2})/g, (whole, hex: string) => {
    const code = parseInt(hex, 16)
    return code < 128 ? String.fromCharCode(code) : whole
  })
}

function param(query: string, key: string): string | null {
  const found: string[] = []
  for (const part of query.split('&')) {
    if (!part) continue
    const at = part.indexOf('=')
    const name = at < 0 ? part : part.slice(0, at)
    if (decodeKey(name) === key) found.push(at < 0 ? '' : part.slice(at + 1))
  }
  if (found.length > 1) throw new Reject()
  return found[0] ?? null
}

function nodeId(query: string): string | null {
  const raw = param(query, 'node-id')
  if (raw === null) return null
  const match = NODE_RAW.exec(raw)
  if (!match) throw new Reject()
  return `${match[1]}-${match[2]}`
}

const youtube: Parser = (host, segments, query) => {
  let video: string | undefined
  if (host === 'youtu.be') {
    if (segments.length !== 1) throw new Reject()
    video = segments[0]
  } else if (segments.length === 1 && segments[0] === 'watch') {
    video = param(query, 'v') || ''
  } else if (segments.length === 2 && ['shorts', 'embed', 'live'].includes(segments[0] ?? '')) {
    video = segments[1]
  } else {
    throw new Reject()
  }
  return { provider: 'youtube', fields: { id: need(ID_YOUTUBE, video) } }
}

const vimeo: Parser = (host, segments, query) => {
  let video: string | undefined
  let pathHash: string | null = null
  if (host === 'player.vimeo.com') {
    if (segments.length !== 2 || segments[0] !== 'video') throw new Reject()
    video = segments[1]
  } else if (segments.length === 1) {
    video = segments[0]
  } else if (segments.length === 2) {
    video = segments[0]
    pathHash = segments[1] ?? null
  } else {
    throw new Reject()
  }
  const fields: Record<string, string> = { id: need(ID_VIMEO, video) }
  const queryHash = param(query, 'h')
  if (pathHash !== null) {
    need(HASH_VIMEO, pathHash)
    if (queryHash !== null && queryHash !== pathHash) throw new Reject()
    fields.h = pathHash
  } else if (queryHash !== null) {
    fields.h = need(HASH_VIMEO, queryHash)
  }
  return { provider: 'vimeo', fields }
}

const loom: Parser = (_host, segments) => {
  if (segments.length !== 2) throw new Reject()
  if (segments[0] === 'embed')
    return { provider: 'loom', fields: { id: need(ID_LOOM, segments[1]) } }
  if (segments[0] === 'share') {
    const match = SLUG_LOOM.exec(segments[1] ?? '')
    if (!match?.[1]) throw new Reject()
    return { provider: 'loom', fields: { id: match[1] } }
  }
  throw new Reject()
}

const figma: Parser = (_host, segments, query) => {
  const kind = FIGMA_KINDS.get(segments[0] ?? '')
  if ((segments.length !== 2 && segments.length !== 3) || kind === undefined) throw new Reject()
  if (segments.length === 3) need(SLUG_FIGMA, segments[2])
  const fields: Record<string, string> = { id: need(KEY_FIGMA, segments[1]), k: kind }
  const at = nodeId(query)
  if (at !== null) fields.n = at
  return { provider: 'figma', fields }
}

const google: Parser = (_host, segments, query) => {
  if ((segments.length !== 3 && segments.length !== 4) || segments[1] !== 'd') throw new Reject()
  let provider: string
  let suffixes: string[]
  if (segments[0] === 'spreadsheets') {
    provider = 'google_sheets'
    suffixes = ['edit', 'view', 'htmlview', 'preview']
  } else if (segments[0] === 'document') {
    provider = 'google_docs'
    suffixes = ['edit', 'view', 'preview']
  } else {
    throw new Reject()
  }
  if (segments.length === 4 && !suffixes.includes(segments[3] ?? '')) throw new Reject()
  const fields: Record<string, string> = { id: need(ID_GOOGLE, segments[2]) }
  if (provider === 'google_sheets') {
    const gid = param(query, 'gid')
    if (gid !== null) fields.gid = need(GID, gid)
  }
  const key = param(query, 'resourcekey')
  if (key !== null) fields.resourcekey = need(RESOURCE_KEY, key)
  return { provider, fields }
}

const PARSERS = new Map<string, Parser>([
  ['youtube.com', youtube],
  ['www.youtube.com', youtube],
  ['m.youtube.com', youtube],
  ['youtu.be', youtube],
  ['vimeo.com', vimeo],
  ['www.vimeo.com', vimeo],
  ['player.vimeo.com', vimeo],
  ['www.loom.com', loom],
  ['loom.com', loom],
  ['www.figma.com', figma],
  ['figma.com', figma],
  ['docs.google.com', google],
])

export function parseEmbedUrl(url: unknown): EmbedRef | null {
  if (typeof url !== 'string' || !url || url.length > MAX_URL) return null
  if (UNSAFE.test(url)) return null
  const match = URL_SPLIT.exec(url)
  if (!match) return null
  const authority = (match[1] ?? '').toLowerCase()
  const path = match[2]
  let query = match[3] ?? ''
  const parser = PARSERS.get(authority)
  if (!parser || path === undefined || ENCODED_SEPARATORS.test(path)) return null
  const segments = path.slice(1).split('/')
  if (segments.length && segments[segments.length - 1] === '') segments.pop()
  try {
    if (authority === 'docs.google.com' && match[4]) {
      const fragmentGid = param(match[4], 'gid')
      if (fragmentGid !== null) query = query ? `${query}&gid=${fragmentGid}` : `gid=${fragmentGid}`
    }
    return parser(authority, segments, query)
  } catch (error) {
    if (error instanceof Reject) return null
    throw error
  }
}

export function canEmbed(url: unknown): boolean {
  return parseEmbedUrl(url) !== null
}

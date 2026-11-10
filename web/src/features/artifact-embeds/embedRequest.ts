export const MAX_EMBED_TITLE = 200

export type EmbedProvider = 'youtube' | 'vimeo' | 'loom' | 'figma'

export interface EmbedRequest {
  provider: EmbedProvider
  fields: Record<string, string>
  title: string
}

interface ProviderInfo {
  name: string
  noun: string
  allow: string
  required: readonly string[]
  optional: readonly string[]
}

const FIELD_PATTERNS: Record<string, RegExp> = {
  youtube_id: /^[A-Za-z0-9_-]{11}$/,
  vimeo_id: /^[0-9]{1,12}$/,
  vimeo_h: /^[0-9a-f]{6,20}$/,
  loom_id: /^[0-9a-f]{32}$/,
  figma_id: /^[A-Za-z0-9]{10,64}$/,
  figma_k: /^(?:design|proto|board)$/,
  figma_n: /^[0-9]{1,20}-[0-9]{1,20}$/,
}

export const EMBED_PROVIDERS: Record<EmbedProvider, ProviderInfo> = {
  youtube: {
    name: 'YouTube',
    noun: 'video',
    allow: 'autoplay; encrypted-media; picture-in-picture; fullscreen',
    required: ['id'],
    optional: [],
  },
  vimeo: {
    name: 'Vimeo',
    noun: 'video',
    allow: 'autoplay; fullscreen; picture-in-picture',
    required: ['id'],
    optional: ['h'],
  },
  loom: { name: 'Loom', noun: 'video', allow: 'fullscreen', required: ['id'], optional: [] },
  figma: {
    name: 'Figma',
    noun: 'design',
    allow: 'fullscreen',
    required: ['id', 'k'],
    optional: ['n'],
  },
}

const hasControl = (value: string): boolean =>
  [...value].some((char) => char.charCodeAt(0) < 32 || char.charCodeAt(0) === 127)

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

const isProvider = (value: unknown): value is EmbedProvider =>
  typeof value === 'string' && Object.prototype.hasOwnProperty.call(EMBED_PROVIDERS, value)

export function parseEmbedRequest(data: unknown): EmbedRequest | null {
  if (!isRecord(data) || data.type !== 'agnes:embed-play' || data.v !== 1) return null
  const provider = data.provider
  if (!isProvider(provider)) return null
  const title = data.title
  if (typeof title !== 'string' || title.length === 0 || title.length > MAX_EMBED_TITLE) return null
  const raw = data.fields
  if (!isRecord(raw)) return null
  const info = EMBED_PROVIDERS[provider]
  const allowed = [...info.required, ...info.optional]
  const keys = Object.keys(raw)
  if (keys.some((key) => !allowed.includes(key))) return null
  const fields: Record<string, string> = {}
  for (const key of allowed) {
    const value = raw[key]
    if (value === undefined) {
      if (info.required.includes(key)) return null
      continue
    }
    const pattern = FIELD_PATTERNS[`${provider}_${key}`]
    if (typeof value !== 'string' || hasControl(value) || !pattern?.test(value)) return null
    fields[key] = value
  }
  return { provider, fields, title }
}

export function playerSrc(readerOrigin: string, request: EmbedRequest): string {
  const params = new URLSearchParams()
  params.set('p', request.provider)
  for (const key of ['id', 'h', 'k', 'n']) {
    const value = request.fields[key]
    if (value !== undefined) params.set(key, value)
  }
  return `${readerOrigin}/_embed/play?${params.toString()}`
}

export function publicLink(request: EmbedRequest): string {
  const f = request.fields
  if (request.provider === 'youtube')
    return `https://www.youtube.com/watch?${new URLSearchParams({ v: f.id ?? '' }).toString()}`
  if (request.provider === 'vimeo')
    return `https://vimeo.com/${f.id}${f.h ? `/${f.h}` : ''}`
  if (request.provider === 'loom') return `https://www.loom.com/share/${f.id}`
  const node = f.n ? `?${new URLSearchParams({ 'node-id': f.n }).toString()}` : ''
  return `https://www.figma.com/${f.k}/${f.id}${node}`
}

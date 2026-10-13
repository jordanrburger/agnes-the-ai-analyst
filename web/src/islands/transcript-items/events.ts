export const NOTICE = 'agnes:transcript-notice'
export const NOTICE_ACTION = 'agnes:transcript-notice-action'
export const NOTICE_RETIRE = 'agnes:transcript-notice-retire'
export const ARTIFACT = 'agnes:transcript-artifact'
export const CLEAR = 'agnes:transcript-clear'

export type Tone = 'info' | 'warn' | 'error'

export type NoticeDetail = {
  id: string
  slot: HTMLElement
  text: string
  tone: Tone
  detail?: string
  actionLabel?: string
}

export type ArtifactItem = {
  id: string
  version: number
  url: string
  title: string
  created: boolean
  visibility?: string
  audience?: string
}

export type ArtifactDetail = {
  id: string
  slot: HTMLElement
  artifact: ArtifactItem
  undoable: boolean
}

function record(value: unknown): Record<string, unknown> | null {
  return typeof value === 'object' && value !== null ? (value as Record<string, unknown>) : null
}

function text(value: unknown): string | undefined {
  return typeof value === 'string' && value ? value : undefined
}

export function asNotice(detail: unknown): NoticeDetail | null {
  const d = record(detail)
  if (!d || typeof d.id !== 'string' || !(d.slot instanceof HTMLElement) || !text(d.text))
    return null
  const tone: Tone = d.tone === 'error' ? 'error' : d.tone === 'info' ? 'info' : 'warn'
  return {
    id: d.id,
    slot: d.slot,
    text: d.text as string,
    tone,
    detail: text(d.detail),
    actionLabel: text(d.actionLabel),
  }
}

const READER_URL = /^https:\/\/[^/]+\/p\/[A-Za-z0-9_-]+$/

export function asArtifact(detail: unknown): ArtifactDetail | null {
  const d = record(detail)
  const a = record(d?.artifact)
  if (!d || !a || typeof d.id !== 'string' || !(d.slot instanceof HTMLElement)) return null
  const url = typeof a.url === 'string' ? a.url.replace(/\/+$/, '') : ''
  if (
    !READER_URL.test(url) ||
    !text(a.id) ||
    !Number.isInteger(a.version) ||
    (a.version as number) < 1
  )
    return null
  return {
    id: d.id,
    slot: d.slot,
    undoable: d.undoable === true,
    artifact: {
      id: a.id as string,
      version: a.version as number,
      url,
      title: text(a.title) ?? 'Untitled artifact',
      created: a.created === true,
      visibility: text(a.visibility),
      audience: text(a.audience),
    },
  }
}

export function idOf(detail: unknown): string | null {
  const d = record(detail)
  return d && typeof d.id === 'string' ? d.id : null
}

import type { NotificationItem } from '../api'

export type PanelSpec =
  | { name: 'mention'; artifactId: string; threadId: string; openUrl: string | null }
  | { name: 'share'; artifactId: string; openUrl: string | null }

type PanelItem = Pick<NotificationItem, 'kind' | 'url' | 'target_id'>

const THREAD_HASH = /^#rv-thread-([A-Za-z0-9_-]+)$/

export function threadIdFromUrl(url: string | null | undefined): string | null {
  if (!url) return null
  try {
    const match = THREAD_HASH.exec(new URL(url, 'http://agnes.invalid').hash)
    return match?.[1] ?? null
  } catch {
    return null
  }
}

export function panelFor(item: PanelItem): PanelSpec | null {
  const artifactId = item.target_id
  if (!artifactId) return null
  if (item.kind === 'artifact_mention') {
    const threadId = threadIdFromUrl(item.url)
    return threadId ? { name: 'mention', artifactId, threadId, openUrl: item.url ?? null } : null
  }
  if (item.kind === 'artifact_share') {
    return { name: 'share', artifactId, openUrl: item.url ?? null }
  }
  return null
}

export function detailsSrc(artifactId: string): string {
  return `/artifacts/${encodeURIComponent(artifactId)}?embedded=1`
}

export function detailsHref(artifactId: string): string {
  return `/artifacts/${encodeURIComponent(artifactId)}`
}

export interface BodyParts {
  event: string
  details: string[]
}

export function bodyParts(body: string | null | undefined): BodyParts {
  const [event = '', ...details] = (body ?? '')
    .split(' · ')
    .map((part) => part.trim())
    .filter(Boolean)
  return { event, details }
}

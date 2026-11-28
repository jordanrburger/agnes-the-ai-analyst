import type { ApiClient } from '../../api/client'
import { validLanguage } from './arrival'

export async function embedSrc(
  api: ApiClient,
  artifact: { id: string; url?: string | null },
  version: number,
  vs?: number | null,
  opts: {
    reading?: boolean
    pageId?: string
    hash?: string
    onTicket?: (ticket: string | null) => void
    utm?: readonly (readonly [string, string])[]
    lang?: string | null
    scheme?: 'light' | 'dark'
  } = {},
): Promise<string | null> {
  if (!artifact.url) return null
  const { data, error } = await api.POST('/api/artifacts/{artifact_id}/embed-codes', {
    params: { path: { artifact_id: artifact.id } },
    body: {
      versions: [version],
      ...(opts.pageId ? { page_id: opts.pageId } : {}),
      ...(opts.reading ? { purpose: 'view' } : {}),
    },
  } as never)
  if (error || !data) return null
  const minted = data as { codes?: Record<string, string>; frames?: Record<string, string> | null }
  const code = minted.codes?.[String(version)]
  if (!code) return null
  opts.onTicket?.(minted.frames?.[String(version)] ?? null)
  const params = new URLSearchParams({ c: code })
  const base = String(artifact.url).replace(/\/+$/, '')
  if (opts.reading) params.set('view', '1')
  if (opts.reading) for (const [name, value] of opts.utm ?? []) params.set(name, value)
  if (opts.reading && validLanguage(opts.lang)) params.set('lang', opts.lang)
  if (opts.scheme) params.set('scheme', opts.scheme)
  const hash = opts.hash ?? ''
  if (opts.pageId)
    return `${base}/pages/${encodeURIComponent(opts.pageId)}/v/${version}/embed?${params.toString()}${hash}`
  if (vs && vs !== version) params.set('vs', String(vs))
  return `${base}/v/${version}/embed?${params.toString()}${hash}`
}

export function readingFrameKey(
  version: number,
  compareFrom: number | null,
  tick: number,
  lang: string | null,
  scheme = '',
): string {
  return `${version}:${compareFrom ?? ''}:${tick}:${lang ?? ''}:${scheme}`
}

export function pageFrameKey(
  pageId: string,
  version: number,
  tick: number,
  lang: string | null,
  scheme = '',
): string {
  return `${pageId}:${version}:${tick}:${lang ?? ''}:${scheme}`
}

export function accessRequestHref(url: string | null | undefined): string | null {
  const share = url?.match(/\/p\/([^/?#]+)/)?.[1]
  return share ? `/artifacts-access?share=${share}` : null
}

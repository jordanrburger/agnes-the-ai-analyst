import { keepPreviousData, useQueries } from '@tanstack/react-query'
import { useEffect, useRef } from 'react'
import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type Thumb = components['schemas']['ArtifactThumb']
type Item = { id: string; thumb?: Thumb | null }

export const BUNDLE_SIZE = 50
export const GRID_CARD_WIDTH = 300
export const SMALL_CARD_WIDTH = 120

export function pickWidth(widths: number[], cssWidth: number, density: number): number | null {
  const sorted = [...new Set(widths)].sort((a, b) => a - b)
  if (sorted.length === 0) return null
  const need = cssWidth * density
  return sorted.find((width) => width >= need) ?? sorted[sorted.length - 1] ?? null
}

export function bundleChunks(pages: Item[][], width: number): { ids: string[]; shas: string }[] {
  const chunks: { ids: string[]; shas: string }[] = []
  for (const page of pages) {
    const seen = new Set<string>()
    const eligible = page.filter((item) => {
      if (!item.thumb?.sha[String(width)] || seen.has(item.id)) return false
      seen.add(item.id)
      return true
    })
    for (let start = 0; start < eligible.length; start += BUNDLE_SIZE) {
      const part = eligible.slice(start, start + BUNDLE_SIZE)
      const ids = part.map((item) => item.id).sort()
      const byId = new Map(part.map((item) => [item.id, item.thumb?.sha[String(width)] ?? '']))
      chunks.push({ ids, shas: ids.map((id) => byId.get(id)).join(',') })
    }
  }
  return chunks
}

function firstWidths(pages: Item[][]): number[] {
  for (const page of pages)
    for (const item of page) if (item.thumb?.widths.length) return item.thumb.widths
  return []
}

export function useThumbs(
  client: ApiClient,
  pages: Item[][],
  cssWidth: number,
  enabled: boolean,
  onNewer: () => void,
): (id: string) => string | null {
  const density = typeof window === 'undefined' ? 1 : window.devicePixelRatio || 1
  const width = pickWidth(firstWidths(pages), cssWidth, density)
  const chunks = width && enabled ? bundleChunks(pages, width) : []
  const results = useQueries({
    queries: chunks.map((chunk) => ({
      queryKey: ['artifact-thumbs', width, chunk.ids.join(','), chunk.shas] as const,
      queryFn: () =>
        unwrap(
          client.GET('/api/artifacts/thumbs', {
            params: { query: { w: width ?? 0, ids: chunk.ids.join(',') } },
          }),
        ),
      staleTime: 0,
      refetchOnWindowFocus: true,
      retry: false,
      placeholderData: keepPreviousData,
    })),
  })
  const listed = new Map<string, string>()
  for (const page of pages)
    for (const item of page) {
      const sha = width ? item.thumb?.sha[String(width)] : undefined
      if (sha) listed.set(item.id, sha)
    }
  const images = new Map<string, string>()
  const newer: string[] = []
  for (const result of results)
    for (const [id, item] of Object.entries(result.data ?? {})) {
      images.set(id, `data:image/webp;base64,${item.webp}`)
      if (!result.isPlaceholderData && listed.has(id) && listed.get(id) !== item.sha)
        newer.push(`${id}:${item.sha}`)
    }
  const reported = useRef(new Set<string>())
  const signature = newer.sort().join(',')
  const notify = useRef(onNewer)
  notify.current = onNewer
  useEffect(() => {
    if (!signature || reported.current.has(signature)) return
    reported.current.add(signature)
    notify.current()
  }, [signature])
  const placeholders = new Map<string, string>()
  for (const page of pages)
    for (const item of page) if (item.thumb) placeholders.set(item.id, item.thumb.placeholder)
  return (id) => {
    if (!enabled || !placeholders.has(id)) return null
    return images.get(id) ?? placeholders.get(id) ?? null
  }
}

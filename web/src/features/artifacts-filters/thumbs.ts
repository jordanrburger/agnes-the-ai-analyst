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

export type BundleChunk = { width: number; ids: string[]; shas: string }

export function bundleChunks(pages: Item[][], cssWidth: number, density: number): BundleChunk[] {
  const chunks: BundleChunk[] = []
  for (const page of pages) {
    const seen = new Set<string>()
    const byWidth = new Map<number, { id: string; sha: string }[]>()
    for (const item of page) {
      if (!item.thumb || seen.has(item.id)) continue
      const width = pickWidth(item.thumb.widths, cssWidth, density)
      const sha = width ? item.thumb.sha[String(width)] : undefined
      if (!width || !sha) continue
      seen.add(item.id)
      byWidth.set(width, [...(byWidth.get(width) ?? []), { id: item.id, sha }])
    }
    for (const width of [...byWidth.keys()].sort((a, b) => b - a)) {
      const members = byWidth.get(width) ?? []
      for (let start = 0; start < members.length; start += BUNDLE_SIZE) {
        const part = members.slice(start, start + BUNDLE_SIZE)
        const ids = part.map((m) => m.id).sort()
        const shaOf = new Map(part.map((m) => [m.id, m.sha]))
        chunks.push({ width, ids, shas: ids.map((id) => shaOf.get(id)).join(',') })
      }
    }
  }
  return chunks
}

export function bundleChanges(
  chunk: BundleChunk,
  bundle: Record<string, { sha: string }>,
): { newer: string[]; omitted: string[] } {
  const listed = chunk.shas.split(',')
  const newer: string[] = []
  const omitted: string[] = []
  chunk.ids.forEach((id, index) => {
    const got = bundle[id]
    if (!got) omitted.push(id)
    else if (got.sha !== listed[index]) newer.push(`${id}:${got.sha}`)
  })
  return { newer, omitted }
}

export function useThumbs(
  client: ApiClient,
  pages: Item[][],
  cssWidth: number,
  enabled: boolean,
  onChanged: () => void,
): (id: string) => string | null {
  const density = typeof window === 'undefined' ? 1 : window.devicePixelRatio || 1
  const chunks = enabled ? bundleChunks(pages, cssWidth, density) : []
  const results = useQueries({
    queries: chunks.map((chunk) => ({
      queryKey: ['artifact-thumbs', chunk.width, chunk.ids.join(','), chunk.shas] as const,
      queryFn: () =>
        unwrap(
          client.GET('/api/artifacts/thumbs', {
            params: { query: { w: chunk.width, ids: chunk.ids.join(',') } },
          }),
        ),
      staleTime: 0,
      refetchOnWindowFocus: true,
      retry: false,
      placeholderData: keepPreviousData,
    })),
  })
  const images = new Map<string, string>()
  const omitted = new Set<string>()
  const changes: string[] = []
  results.forEach((result, index) => {
    const chunk = chunks[index]
    const bundle = result.data ?? {}
    for (const [id, item] of Object.entries(bundle))
      images.set(id, `data:image/webp;base64,${item.webp}`)
    if (!chunk || !result.isSuccess || result.isPlaceholderData) return
    const found = bundleChanges(chunk, bundle)
    for (const id of found.omitted) omitted.add(id)
    changes.push(...found.newer, ...found.omitted.map((id) => `${id}:gone`))
  })
  const reported = useRef(new Set<string>())
  const signature = changes.sort().join(',')
  const notify = useRef(onChanged)
  notify.current = onChanged
  useEffect(() => {
    if (!signature || reported.current.has(signature)) return
    reported.current.add(signature)
    notify.current()
  }, [signature])
  const placeholders = new Map<string, string>()
  for (const page of pages)
    for (const item of page) if (item.thumb) placeholders.set(item.id, item.thumb.placeholder)
  return (id) => {
    if (!enabled || !placeholders.has(id) || omitted.has(id)) return null
    return images.get(id) ?? placeholders.get(id) ?? null
  }
}

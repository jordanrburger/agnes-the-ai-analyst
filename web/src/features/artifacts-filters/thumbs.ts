import { useQueries } from '@tanstack/react-query'
import { sessionFetch } from '../../api/sessionExpiry'
import type { components } from '../../api/schema'

export type Thumb = components['schemas']['ArtifactThumb']
type Bundle = Record<string, { sha: string; webp: string }>

export const BUNDLE_SIZE = 50
export const GRID_CARD_WIDTH = 300
export const SMALL_CARD_WIDTH = 120

export function pickWidth(widths: number[], cssWidth: number, density: number): number | null {
  const sorted = [...new Set(widths)].sort((a, b) => a - b)
  if (sorted.length === 0) return null
  const need = cssWidth * density
  return sorted.find((width) => width >= need) ?? sorted[sorted.length - 1] ?? null
}

export function bundleChunks(
  items: { id: string; thumb?: Thumb | null }[],
  width: number,
): { ids: string[]; shas: string }[] {
  const seen = new Set<string>()
  const eligible = items.filter((item) => {
    if (!item.thumb?.sha[String(width)] || seen.has(item.id)) return false
    seen.add(item.id)
    return true
  })
  const chunks: { ids: string[]; shas: string }[] = []
  for (let start = 0; start < eligible.length; start += BUNDLE_SIZE) {
    const part = eligible.slice(start, start + BUNDLE_SIZE)
    const ids = part.map((item) => item.id).sort()
    const byId = new Map(part.map((item) => [item.id, item.thumb?.sha[String(width)] ?? '']))
    chunks.push({ ids, shas: ids.map((id) => byId.get(id)).join(',') })
  }
  return chunks
}

async function fetchBundle(width: number, ids: string[]): Promise<Bundle> {
  const query = new URLSearchParams({ w: String(width), ids: ids.join(',') })
  const response = await sessionFetch(`/api/artifacts/thumbs?${query.toString()}`, {
    credentials: 'same-origin',
    headers: { Accept: 'application/json' },
  })
  if (!response.ok) return {}
  return (await response.json()) as Bundle
}

export function useThumbs(
  items: { id: string; thumb?: Thumb | null }[],
  cssWidth: number,
  enabled = true,
): (id: string) => string | null {
  const density = typeof window === 'undefined' ? 1 : window.devicePixelRatio || 1
  const width = pickWidth(
    items.flatMap((item) => item.thumb?.widths ?? []),
    cssWidth,
    density,
  )
  const chunks = width && enabled ? bundleChunks(items, width) : []
  const results = useQueries({
    queries: chunks.map((chunk) => ({
      queryKey: ['artifact-thumbs', width, chunk.ids.join(','), chunk.shas] as const,
      queryFn: () => fetchBundle(width ?? 0, chunk.ids),
      staleTime: 0,
      refetchOnWindowFocus: true,
      retry: false,
    })),
  })
  const images = new Map<string, string>()
  for (const result of results)
    for (const [id, item] of Object.entries(result.data ?? {}))
      images.set(id, item.sha + ':' + item.webp)
  const thumbs = new Map(items.map((item) => [item.id, item.thumb]))
  return (id) => {
    const thumb = thumbs.get(id)
    if (!thumb || !enabled) return null
    const stored = images.get(id)
    const sha = width ? thumb.sha[String(width)] : undefined
    if (stored && sha && stored.startsWith(sha + ':'))
      return `data:image/webp;base64,${stored.slice(sha.length + 1)}`
    return thumb.placeholder
  }
}

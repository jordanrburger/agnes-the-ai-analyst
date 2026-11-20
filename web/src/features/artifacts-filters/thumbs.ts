import { keepPreviousData, useQueries } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type Thumb = components['schemas']['ArtifactThumb']
type Item = { id: string; thumb?: Thumb | null; at?: string }

export const CHUNK_SIZE = 8
export const AHEAD_PX = 320
export const GRID_CARD_WIDTH = 300
export const SMALL_CARD_WIDTH = 120

export function pickWidth(widths: number[], cssWidth: number, density: number): number | null {
  const sorted = [...new Set(widths)].sort((a, b) => a - b)
  if (sorted.length === 0) return null
  const need = cssWidth * density
  return sorted.find((width) => width >= need) ?? sorted[sorted.length - 1] ?? null
}

export type BundleChunk = { width: number; ids: string[]; shas: string; at: string[] }

type Eligible = { id: string; sha: string; width: number; at: Set<string> }

export function bundleChunks(pages: Item[][], cssWidth: number, density: number): BundleChunk[] {
  const chunks: BundleChunk[] = []
  for (const page of pages) {
    const byId = new Map<string, Eligible>()
    const eligible: Eligible[] = []
    for (const item of page) {
      if (!item.thumb) continue
      const known = byId.get(item.id)
      if (known) {
        known.at.add(item.at ?? item.id)
        continue
      }
      const width = pickWidth(item.thumb.widths, cssWidth, density)
      const sha = width ? item.thumb.sha[String(width)] : undefined
      if (!width || !sha) continue
      const entry = { id: item.id, sha, width, at: new Set([item.at ?? item.id]) }
      byId.set(item.id, entry)
      eligible.push(entry)
    }
    for (let start = 0; start < eligible.length; start += CHUNK_SIZE) {
      const part = eligible.slice(start, start + CHUNK_SIZE)
      for (const width of [...new Set(part.map((m) => m.width))].sort((a, b) => b - a)) {
        const members = part.filter((m) => m.width === width)
        const ids = members.map((m) => m.id).sort()
        const shaOf = new Map(members.map((m) => [m.id, m.sha]))
        chunks.push({
          width,
          ids,
          shas: ids.map((id) => shaOf.get(id)).join(','),
          at: [...new Set(members.flatMap((m) => [...m.at]))],
        })
      }
    }
  }
  return chunks
}

export function chunkWanted(chunk: BundleChunk, seen: ReadonlySet<string> | null): boolean {
  return seen === null || chunk.at.some((id) => seen.has(id))
}

export function withSeen(prev: ReadonlySet<string>, fresh: string[]): ReadonlySet<string> {
  return fresh.every((id) => prev.has(id)) ? prev : new Set([...prev, ...fresh])
}

function cardElements(node: Node): HTMLElement[] {
  if (!(node instanceof HTMLElement)) return []
  const inside = [...node.querySelectorAll<HTMLElement>('[data-card-id]')]
  return node.dataset.cardId ? [node, ...inside] : inside
}

export function useSeenCards(active: boolean): ReadonlySet<string> | null {
  const [seen, setSeen] = useState<ReadonlySet<string>>(() => new Set())
  const observable =
    typeof IntersectionObserver !== 'undefined' && typeof MutationObserver !== 'undefined'
  useEffect(() => {
    if (!active || !observable) return
    const observer = new IntersectionObserver(
      (entries) => {
        const fresh = entries
          .filter((entry) => entry.isIntersecting)
          .map((entry) => (entry.target as HTMLElement).dataset.cardId)
          .filter((id): id is string => !!id)
        if (fresh.length > 0) setSeen((prev) => withSeen(prev, fresh))
      },
      { rootMargin: `0px 0px ${AHEAD_PX}px 0px` },
    )
    for (const element of cardElements(document.body)) observer.observe(element)
    const mutations = new MutationObserver((records) => {
      for (const record of records) {
        for (const node of record.removedNodes)
          for (const element of cardElements(node)) observer.unobserve(element)
        for (const node of record.addedNodes)
          for (const element of cardElements(node)) observer.observe(element)
      }
    })
    mutations.observe(document.body, { childList: true, subtree: true })
    return () => {
      mutations.disconnect()
      observer.disconnect()
    }
  }, [active, observable])
  return observable ? seen : null
}

export type ThumbChange = { key: string; id: string }

export function bundleChanges(
  owner: string,
  chunk: Pick<BundleChunk, 'width' | 'ids' | 'shas'>,
  bundle: Record<string, { sha: string }>,
): { changes: ThumbChange[]; omitted: string[]; present: string[] } {
  const listed = chunk.shas.split(',')
  const changes: ThumbChange[] = []
  const omitted: string[] = []
  const present: string[] = []
  chunk.ids.forEach((id, index) => {
    const got = bundle[id]
    const base = JSON.stringify([owner, id, chunk.width, listed[index] ?? ''])
    if (!got) {
      omitted.push(id)
      changes.push({ key: `${base}gone`, id })
      return
    }
    present.push(id)
    if (got.sha !== listed[index]) changes.push({ key: `${base}newer:${got.sha}`, id })
  })
  return { changes, omitted, present }
}

export function settleChanges(
  reported: Map<string, string>,
  changes: ThumbChange[],
  present: Set<string>,
  listed: Set<string>,
): boolean {
  const current = new Set(changes.map((change) => change.key))
  for (const [key, id] of [...reported])
    if (!current.has(key) && (present.has(id) || !listed.has(id))) reported.delete(key)
  let fresh = false
  for (const change of changes)
    if (!reported.has(change.key)) {
      reported.set(change.key, change.id)
      fresh = true
    }
  return fresh
}

export function useThumbs(
  client: ApiClient,
  owner: string,
  pages: Item[][],
  cssWidth: number,
  enabled: boolean,
  onChanged: () => void,
  seen: ReadonlySet<string> | null = null,
): (id: string) => string | null {
  const density = typeof window === 'undefined' ? 1 : window.devicePixelRatio || 1
  const chunks = enabled ? bundleChunks(pages, cssWidth, density) : []
  const results = useQueries({
    queries: chunks.map((chunk) => ({
      enabled: chunkWanted(chunk, seen),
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
  const present = new Set<string>()
  const changes: ThumbChange[] = []
  results.forEach((result, index) => {
    const chunk = chunks[index]
    const bundle = result.data ?? {}
    for (const [id, item] of Object.entries(bundle))
      images.set(id, `data:image/webp;base64,${item.webp}`)
    if (!chunk || !result.isSuccess || result.isPlaceholderData) return
    const found = bundleChanges(owner, chunk, bundle)
    for (const id of found.omitted) omitted.add(id)
    for (const id of found.present) present.add(id)
    changes.push(...found.changes)
  })
  const listed = new Set(chunks.flatMap((chunk) => chunk.ids))
  const reported = useRef(new Map<string, string>())
  const signature = JSON.stringify([
    changes.map((change) => change.key).sort(),
    [...present].sort(),
    [...listed].sort(),
  ])
  const state = useRef({ changes, present, listed, onChanged })
  state.current = { changes, present, listed, onChanged }
  useEffect(() => {
    const now = state.current
    if (settleChanges(reported.current, now.changes, now.present, now.listed)) now.onChanged()
  }, [signature])
  const placeholders = new Map<string, string>()
  for (const page of pages)
    for (const item of page) if (item.thumb) placeholders.set(item.id, item.thumb.placeholder)
  return (id) => {
    if (!enabled || !placeholders.has(id) || omitted.has(id)) return null
    return images.get(id) ?? placeholders.get(id) ?? null
  }
}

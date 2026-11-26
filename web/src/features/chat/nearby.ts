import {
  NEARBY_LIMIT,
  emptyReason,
  placeOf,
  statusReason,
  type NearbyPair,
  type NearbyResult,
  type Place,
} from '../nearby/nearby'
import type { ArtifactsApi } from './artifactsApi'

export type DockNearbyView =
  | { kind: 'off' }
  | { kind: 'notice'; reason: string }
  | { kind: 'empty'; reason: string }
  | {
      kind: 'results'
      items: NearbyResult[]
      partial: boolean
      placeOf: (item: NearbyResult, pair?: NearbyPair) => Place
    }

export const loadDockNearby = async (
  artifacts: ArtifactsApi,
  ref: string,
): Promise<DockNearbyView> => {
  const id = (await artifacts.artifactIdOf(ref).catch(() => null)) ?? ref
  const found = await artifacts.nearby(id, NEARBY_LIMIT)
  if (found.off) return { kind: 'off' }
  const { index, data } = found.answer
  if (index.status !== 'ok') return { kind: 'notice', reason: statusReason(index) }
  if (data.length === 0) return { kind: 'empty', reason: emptyReason(index) }
  const items: NearbyResult[] = data.slice(0, NEARBY_LIMIT)
  const ids = [...new Set(items.map((item) => item.artifact_id))]
  const pairs = await Promise.all(
    ids.map(
      async (target) => [target, await artifacts.readerUrl(target).catch(() => null)] as const,
    ),
  )
  const urls = new Map<string, string>()
  for (const [target, url] of pairs) if (url) urls.set(target, url)
  return {
    kind: 'results',
    items,
    partial: index.partial,
    placeOf: (item, pair) =>
      placeOf(item.artifact_id, pair, item.page_id, urls.get(item.artifact_id), true),
  }
}

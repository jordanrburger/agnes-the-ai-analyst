import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

type Schemas = components['schemas']

export type AttentionSection = Schemas['AttentionSection']
export type UsageSection = Schemas['UsageSection']
export type ExposureSection = Schemas['ExposureSection']
export type LiveDataSection = Schemas['LiveDataSection']
export type ReadingSection = Schemas['ReadingSection']
export type ServicesSection = Schemas['ServicesSection']
export type OutsideArtifact = Schemas['OutsideArtifact']
export type UsageOwner = Schemas['UsageOwner']
export type UsageSurface = Schemas['UsageSurface']
export type DataIdentity = Schemas['DataIdentity']
export type TopRead = Schemas['TopRead']
export type AttentionCondition = Schemas['AttentionCondition']
export type InventoryPage = Schemas['AdminArtifactInventoryPage']
export type InventoryRow = Schemas['AdminArtifactInventoryRow']

export interface InventoryQuery {
  window: WindowDays
  q?: string
  sharing?: string[]
  guests?: boolean
  owner_state?: string[]
  status?: string[]
  kind?: string[]
  live_data?: boolean
  max_opens?: number
  inactive_days?: number
  min_age_days?: number
  sort: string
  direction: 'asc' | 'desc'
}

export const INVENTORY_PATH = '/api/admin/artifacts/inventory'
export const INVENTORY_CSV_CAP = 50_000

export function inventoryCsvHref(query: InventoryQuery): string {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(query)) {
    if (value === undefined || value === '') continue
    if (Array.isArray(value)) for (const item of value) params.append(key, String(item))
    else params.append(key, String(value))
  }
  params.append('format', 'csv')
  return `${INVENTORY_PATH}?${params.toString()}`
}

export const SECTIONS = [
  'attention',
  'usage',
  'exposure',
  'live_data',
  'reading',
  'services',
] as const
export type SectionId = (typeof SECTIONS)[number]
export const WINDOWS = [7, 30, 90] as const
export type WindowDays = (typeof WINDOWS)[number]

interface SectionMap {
  attention: AttentionSection
  usage: UsageSection
  exposure: ExposureSection
  live_data: LiveDataSection
  reading: ReadingSection
  services: ServicesSection
}

export function adminArtifactsApi(api: ApiClient) {
  return {
    section: async <S extends SectionId>(
      section: S,
      window: WindowDays,
      page = 1,
      q = '',
    ): Promise<SectionMap[S]> => {
      const body = await unwrap(
        api.GET('/api/admin/artifacts/overview', {
          params: { query: { section, window, page, ...(q ? { q } : {}) } },
        }),
      )
      if (body.section !== section) throw new Error(`expected the ${section} section`)
      return body as SectionMap[S]
    },
    publicLinkOff: (artifactId: string, reason: string) =>
      unwrap(
        api.POST('/api/admin/artifacts/{artifact_id}/public-link/off', {
          params: { path: { artifact_id: artifactId } },
          body: { reason },
        }),
      ),
    inventory: (query: InventoryQuery, cursor?: string): Promise<InventoryPage> =>
      unwrap(
        api.GET('/api/admin/artifacts/inventory', {
          params: { query: { ...query, limit: 100, ...(cursor ? { cursor } : {}) } },
        }),
      ),
    retryPreviews: (reason: string) =>
      unwrap(api.POST('/api/admin/artifacts/previews/retry-failed', { body: { reason } })),
  }
}

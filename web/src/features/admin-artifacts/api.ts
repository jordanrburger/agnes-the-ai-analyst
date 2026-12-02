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
    retryPreviews: (reason: string) =>
      unwrap(api.POST('/api/admin/artifacts/previews/retry-failed', { body: { reason } })),
  }
}

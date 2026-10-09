import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type MarketplaceFormatGuide = components['schemas']['MarketplaceFormatGuide']

export function marketplaceFormatGuideApi(api: ApiClient) {
  return {
    get: (): Promise<MarketplaceFormatGuide> => unwrap(api.GET('/api/marketplace/format-guide')),
  }
}

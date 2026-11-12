import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { FeatureNews, FeatureOverview, FeaturePage } from './types'

export function agnesFeaturesApi(api: ApiClient) {
  return {
    overview: (): Promise<FeatureOverview> => unwrap(api.GET('/api/agnes-features')),
    page: (slug: string): Promise<FeaturePage> =>
      unwrap(api.GET('/api/agnes-features/{slug}', { params: { path: { slug } } })),
    news: (): Promise<FeatureNews> => unwrap(api.GET('/api/agnes-features/news')),
  }
}

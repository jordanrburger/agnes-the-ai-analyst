import type { components } from '../../../api/schema'
import { call, type ApiClient } from './client'

export type ExposureView = components['schemas']['ExposureView']
export type ExposureScope = ExposureView['scope']

export const exposureKeys = {
  all: ['wallet', 'exposure'] as const,
  get: (scope: ExposureScope, id?: string) =>
    id ? (['wallet', 'exposure', scope, id] as const) : (['wallet', 'exposure', scope] as const),
}

export function exposureApi(api: ApiClient) {
  return {
    get: (scope: ExposureScope, id?: string): Promise<ExposureView> =>
      call(
        api.GET('/api/v1/wallet/finance/exposure', {
          params: { query: id ? { scope, id } : { scope } },
        }),
      ),
  }
}

export type ExposureApi = ReturnType<typeof exposureApi>

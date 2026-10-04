import type { components } from '../../../api/schema'
import { call, type ApiClient } from './client'

export type WalletOverview = components['schemas']['WalletOverview']

export const overviewKeys = {
  all: ['wallet', 'overview'] as const,
}

export function overviewApi(api: ApiClient) {
  return {
    get: (): Promise<WalletOverview> => call(api.GET('/api/v1/wallet/overview')),
  }
}

export type OverviewApi = ReturnType<typeof overviewApi>

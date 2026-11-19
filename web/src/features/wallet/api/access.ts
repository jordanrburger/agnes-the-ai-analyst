import type { components } from '../../../api/schema'
import { withSearch } from '../../../patterns/listState'
import { call, type ApiClient } from './client'

export type FinanceAccess = components['schemas']['FinanceAccessView']
export type FinanceAccessList = components['schemas']['FinanceAccessList']
export type AccessView = components['schemas']['AccessView']

export const ACCESS_LIMIT = 100

export const accessKeys = {
  all: ['wallet', 'accesses'] as const,
  list: (q: string | undefined) => ['wallet', 'accesses', q ?? ''] as const,
}

export function accessApi(api: ApiClient) {
  return {
    accesses: (offset = 0, q?: string): Promise<FinanceAccessList> =>
      call(
        api.GET('/api/v1/wallet/finance/access', {
          params: { query: { limit: ACCESS_LIMIT, offset, ...withSearch(q) } },
        }),
      ),
    revokeAccess: (access_id: string, reason: string): Promise<AccessView> =>
      call(
        api.PUT('/api/v1/wallet/finance/access/{access_id}/revocation', {
          params: { path: { access_id } },
          body: { reason },
        }),
      ),
    narrowAccess: (access_id: string, sharing: string[], reason: string): Promise<AccessView> =>
      call(
        api.PUT('/api/v1/wallet/finance/access/{access_id}/sharing', {
          params: { path: { access_id } },
          body: { sharing, reason },
        }),
      ),
    unlockAccess: (access_id: string, reason: string): Promise<void> =>
      call(
        api.DELETE('/api/v1/wallet/finance/access/{access_id}/sharing-lock', {
          params: { path: { access_id }, query: { reason } },
        }),
      ),
    reprovisionAccess: (access_id: string, reason: string): Promise<AccessView> =>
      call(
        api.POST('/api/v1/wallet/finance/access/{access_id}/provisioning', {
          params: { path: { access_id } },
          body: { reason },
        }),
      ),
  }
}

export type AccessApi = ReturnType<typeof accessApi>

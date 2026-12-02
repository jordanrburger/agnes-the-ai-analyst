import type { components } from '../../../api/schema'
import { withSearch } from '../../../patterns/listState'
import { call, type ApiClient } from './client'

export type FinanceMandate = components['schemas']['FinanceMandateView']
export type FinanceMandatePage = components['schemas']['FinanceMandatePage']
export type MandateStatus = FinanceMandate['status']
export type EffectiveLimits = components['schemas']['EffectiveLimits']
export type MandateState = components['schemas']['MandateState']
export type MandateControlResult = components['schemas']['MandateControlResult']

export const MANDATE_PAGE_LIMIT = 50

export interface MandateQuery {
  status?: MandateStatus
  user?: string
  agent?: string
  mandate?: string
  q?: string
}

export const mandatesKeys = {
  all: ['wallet', 'mandates'] as const,
  list: (query: MandateQuery) =>
    [
      'wallet',
      'mandates',
      'list',
      query.status ?? '',
      query.user ?? '',
      query.agent ?? '',
      query.mandate ?? '',
      query.q ?? '',
    ] as const,
  page: (query: MandateQuery) =>
    [
      'wallet',
      'mandates',
      'first-page',
      query.status ?? '',
      query.user ?? '',
      query.agent ?? '',
      query.mandate ?? '',
      query.q ?? '',
    ] as const,
}

export function mandatesApi(api: ApiClient) {
  return {
    list: (query: MandateQuery, cursor: string | null): Promise<FinanceMandatePage> =>
      call(
        api.GET('/api/v1/wallet/finance/mandates', {
          params: {
            query: {
              limit: MANDATE_PAGE_LIMIT,
              ...(query.status ? { status: query.status } : {}),
              ...(query.user ? { user_id: query.user } : {}),
              ...(query.agent ? { agent_id: query.agent } : {}),
              ...(query.mandate ? { mandate_id: query.mandate } : {}),
              ...withSearch(query.q),
              ...(cursor ? { cursor } : {}),
            },
          },
        }),
      ),
    revoke: (mandate_id: string, reason: string): Promise<MandateControlResult> =>
      call(
        api.PUT('/api/v1/wallet/finance/mandates/{mandate_id}/revocation', {
          params: { path: { mandate_id } },
          body: { reason },
        }),
      ),
  }
}

export type MandatesApi = ReturnType<typeof mandatesApi>

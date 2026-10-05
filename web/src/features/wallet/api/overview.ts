import type { components } from '../../../api/schema'
import { call, type ApiClient } from './client'

export type WalletOverview = components['schemas']['WalletOverview']
export type AttentionItem = WalletOverview['action_items'][number]
export type NoticeItem = Extract<AttentionItem, { source: 'notice' }>
export type SpendTrend = components['schemas']['SpendTrend']
export type TrendBasis = SpendTrend['basis']
export type TopSpend = components['schemas']['TopSpend']
export type TopSpendRow = TopSpend['rows'][number]
export type TopDimension = TopSpend['dimension']
export type NoticeControlResult = components['schemas']['NoticeControlResult']
export type LargestPurchase = components['schemas']['FinancePurchaseView']

export interface SpendPeriod {
  since: string
  until: string
}

export const TOP_LIMIT = 5
export const LARGEST_LIMIT = 5
export const LARGEST_STATES = ['settled', 'signed', 'reserved'] as const

export const overviewKeys = {
  all: ['wallet', 'overview'] as const,
  trend: (period: SpendPeriod, basis: TrendBasis) =>
    ['wallet', 'overview', 'trend', period.since, period.until, basis] as const,
  top: (period: SpendPeriod, dimension: TopDimension) =>
    ['wallet', 'overview', 'top', period.since, period.until, dimension] as const,
  largest: (period: SpendPeriod) =>
    ['wallet', 'overview', 'largest', period.since, period.until] as const,
}

export function overviewApi(api: ApiClient) {
  return {
    get: (): Promise<WalletOverview> => call(api.GET('/api/v1/wallet/overview')),
    trend: (period: SpendPeriod, basis: TrendBasis): Promise<SpendTrend> =>
      call(api.GET('/api/v1/wallet/finance/trend', { params: { query: { ...period, basis } } })),
    top: (period: SpendPeriod, dimension: TopDimension): Promise<TopSpend> =>
      call(
        api.GET('/api/v1/wallet/finance/top', {
          params: { query: { ...period, dimension, limit: TOP_LIMIT } },
        }),
      ),
    largest: async (period: SpendPeriod): Promise<LargestPurchase[]> => {
      const page = await call(
        api.GET('/api/v1/wallet/finance/purchases', {
          params: {
            query: {
              since: `${period.since}T00:00:00Z`,
              until: `${period.until}T00:00:00Z`,
              state: [...LARGEST_STATES],
              sort: 'amount',
              order: 'desc',
              limit: LARGEST_LIMIT,
            },
          },
        }),
      )
      return page.purchases
    },
    acknowledge: (noticeId: string): Promise<NoticeControlResult> =>
      call(
        api.PUT('/api/v1/wallet/notices/{notice_id}/acknowledgement', {
          params: { path: { notice_id: noticeId } },
        }),
      ),
    resolve: (noticeId: string, note: string): Promise<NoticeControlResult> =>
      call(
        api.PUT('/api/v1/wallet/notices/{notice_id}/resolution', {
          params: { path: { notice_id: noticeId } },
          body: { note },
        }),
      ),
  }
}

export type OverviewApi = ReturnType<typeof overviewApi>

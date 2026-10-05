import type { components } from '../../../api/schema'
import { call, type ApiClient } from '../api/client'
import { purchasesKeys } from '../api/purchases'

export type PurchaseDetail = components['schemas']['FinancePurchaseDetail']
export type TimelineEvent = components['schemas']['TimelineEvent']
export type MandateControlResult = components['schemas']['MandateControlResult']
export type MandateState = components['schemas']['MandateState']

export const purchaseDetailKeys = {
  get: (purchaseId: string) => [...purchasesKeys.all, 'detail', purchaseId] as const,
}

export const MANDATES_KEY = ['wallet', 'mandates'] as const

export function purchaseDetailApi(api: ApiClient) {
  return {
    get: (purchase_id: string): Promise<PurchaseDetail> =>
      call(
        api.GET('/api/v1/wallet/finance/purchases/{purchase_id}', {
          params: { path: { purchase_id } },
        }),
      ),
    revokeMandate: (mandate_id: string, reason: string): Promise<MandateControlResult> =>
      call(
        api.PUT('/api/v1/wallet/finance/mandates/{mandate_id}/revocation', {
          params: { path: { mandate_id } },
          body: { reason },
        }),
      ),
  }
}

export type PurchaseDetailApi = ReturnType<typeof purchaseDetailApi>

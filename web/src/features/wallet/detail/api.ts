import { call, type ApiClient } from '../api/client'
import { mandatesKeys, type FinanceMandate } from '../api/mandates'

export const mandateDetailKeys = {
  get: (id: string) => [...mandatesKeys.all, 'detail', id] as const,
}

export function mandateDetailApi(api: ApiClient) {
  return {
    get: (mandate_id: string): Promise<FinanceMandate> =>
      call(
        api.GET('/api/v1/wallet/finance/mandates/{mandate_id}', {
          params: { path: { mandate_id } },
        }),
      ),
  }
}

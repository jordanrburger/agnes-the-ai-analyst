import type { components } from '../../../api/schema'
import { call, type ApiClient } from './client'

export type Merchant = components['schemas']['MerchantView']
export type MerchantStatusBody = components['schemas']['MerchantStatusBody']
export type MerchantControlResult = components['schemas']['MerchantControlResult']

export const merchantsKeys = {
  all: ['wallet', 'merchants'] as const,
}

export function merchantsApi(api: ApiClient) {
  return {
    list: (): Promise<Merchant[]> => call(api.GET('/api/v1/wallet/merchants')),
    setStatus: (merchant_id: string, body: MerchantStatusBody): Promise<MerchantControlResult> =>
      call(
        api.PATCH('/api/v1/wallet/merchants/{merchant_id}', {
          params: { path: { merchant_id } },
          body,
        }),
      ),
  }
}

export type MerchantsApi = ReturnType<typeof merchantsApi>

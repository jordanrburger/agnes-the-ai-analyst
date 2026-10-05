import type { components } from '../../../api/schema'
import { call, type ApiClient } from './client'

export type Allowance = components['schemas']['AllowanceView']
export type AllowanceState = components['schemas']['AllowanceState']
export type AllowanceBody = components['schemas']['AllowanceBody']
export type AllowanceFreezeBody = components['schemas']['AllowanceFreezeBody']
export type AllowanceControlResult = components['schemas']['AllowanceControlResult']

export const allowancesKeys = {
  all: ['wallet', 'allowances'] as const,
}

export function allowancesApi(api: ApiClient) {
  return {
    list: (): Promise<Allowance[]> => call(api.GET('/api/v1/wallet/allowances')),
    set: (user_id: string, body: AllowanceBody): Promise<AllowanceControlResult> =>
      call(
        api.PUT('/api/v1/wallet/allowances/{user_id}', {
          params: { path: { user_id } },
          body,
        }),
      ),
    freeze: (user_id: string, body: AllowanceFreezeBody): Promise<AllowanceControlResult> =>
      call(
        api.PUT('/api/v1/wallet/allowances/{user_id}/freeze', {
          params: { path: { user_id } },
          body,
        }),
      ),
  }
}

export type AllowancesApi = ReturnType<typeof allowancesApi>

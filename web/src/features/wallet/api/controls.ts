import type { components } from '../../../api/schema'
import { call, type ApiClient } from './client'

export type WalletState = components['schemas']['WalletState']

export function controlsApi(api: ApiClient) {
  return {
    freeze: (): Promise<WalletState> => call(api.POST('/api/v1/wallet/freeze')),
    unfreeze: (): Promise<WalletState> => call(api.POST('/api/v1/wallet/unfreeze')),
    resumeScan: (): Promise<WalletState> =>
      call(api.POST('/api/v1/wallet/resume-scan', { body: {} })),
  }
}

export type ControlsApi = ReturnType<typeof controlsApi>

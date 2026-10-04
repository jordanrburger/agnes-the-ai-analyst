import type { components } from '../../../api/schema'
import { call, type ApiClient } from './client'

export type WalletState = components['schemas']['WalletState']
export type WalletControlResult = components['schemas']['WalletControlResult']

function optionalReason(reason?: string): { reason?: string } {
  const text = reason?.trim()
  return text ? { reason: text } : {}
}

export function controlsApi(api: ApiClient) {
  return {
    freeze: (reason: string): Promise<WalletControlResult> =>
      call(api.POST('/api/v1/wallet/freeze', { body: { reason: reason.trim() } })),
    unfreeze: (reason?: string): Promise<WalletControlResult> =>
      call(api.POST('/api/v1/wallet/unfreeze', { body: optionalReason(reason) })),
    resumeScan: (reason: string): Promise<WalletControlResult> =>
      call(api.POST('/api/v1/wallet/resume-scan', { body: { reason: reason.trim() } })),
  }
}

export type ControlsApi = ReturnType<typeof controlsApi>

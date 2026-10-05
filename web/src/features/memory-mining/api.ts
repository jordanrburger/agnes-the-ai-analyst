import type { ApiClient } from '../../api/client'
import type { components } from '../../api/schema'
import { unwrap } from '../../api/errors'

export type ConsentState = components['schemas']['ConsentState']

export function memoryMiningApi(api: ApiClient) {
  return {
    consent: (): Promise<ConsentState> => unwrap(api.GET('/api/studio/memory-mining/consent')),
    setConsent: (opt_in: boolean): Promise<ConsentState> =>
      unwrap(api.POST('/api/studio/memory-mining/consent', { body: { opt_in } })),
  }
}

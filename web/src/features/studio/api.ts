import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { StudioDomain } from './types'

export function studioApi(api: ApiClient) {
  return {
    listDomains: (): Promise<StudioDomain[]> => unwrap(api.GET('/api/studio/domains')),
  }
}

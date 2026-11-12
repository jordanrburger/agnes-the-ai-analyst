import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type SetupAdvancedGuide = components['schemas']['SetupAdvancedGuide']

export function setupAdvancedApi(api: ApiClient) {
  return {
    guide: (): Promise<SetupAdvancedGuide> => unwrap(api.GET('/api/setup-advanced')),
  }
}

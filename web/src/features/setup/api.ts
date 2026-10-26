import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type SetupInstall = components['schemas']['SetupInstall']

export function setupApi(api: ApiClient) {
  return {
    install: (): Promise<SetupInstall> => unwrap(api.GET('/api/setup/install')),
  }
}

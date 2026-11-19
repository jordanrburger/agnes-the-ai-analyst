import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { NavPin, NavPinList, NavPinTarget } from './types'

export const navPinsApi = (api: ApiClient) => ({
  list: (): Promise<NavPinList> => unwrap(api.GET('/api/nav-pins')),
  create: (target: NavPinTarget): Promise<NavPin> =>
    unwrap(
      api.POST('/api/nav-pins', {
        body: {
          kind: target.kind,
          app_slug: target.app_slug,
          ...(target.kind === 'app_tab' ? { tab_id: target.tab_id } : {}),
        },
      }),
    ),
  remove: async (id: string): Promise<void> => {
    await unwrap(api.DELETE('/api/nav-pins/{pin_id}', { params: { path: { pin_id: id } } }))
  },
})

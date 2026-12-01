import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { AppMenuList, AppMenuSave, AppMenuSection } from './types'

export const appMenuApi = (api: ApiClient) => ({
  list: (): Promise<AppMenuList> => unwrap(api.GET('/api/app-menu')),
  save: (slug: string, body: AppMenuSave): Promise<AppMenuSection> =>
    unwrap(api.PUT('/api/app-menu/{slug}', { params: { path: { slug } }, body })),
  remove: async (slug: string): Promise<void> => {
    await unwrap(api.DELETE('/api/app-menu/{slug}', { params: { path: { slug } } }))
  },
})

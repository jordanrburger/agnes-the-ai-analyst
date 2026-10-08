import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type {
  AdminDisableResponse,
  CreateMarketplaceRequest,
  GrantResponse,
  Marketplace,
  MarketplaceSyncResult,
  Plugin,
  UpdateMarketplaceRequest,
} from './types'

export function marketplacesApi(api: ApiClient) {
  return {
    list: (): Promise<Marketplace[]> => unwrap(api.GET('/api/marketplaces')),
    plugins: (marketplace_id: string): Promise<Plugin[]> =>
      unwrap(
        api.GET('/api/marketplaces/{marketplace_id}/plugins', {
          params: { path: { marketplace_id } },
        }),
      ),
    pluginGrants: (): Promise<GrantResponse[]> =>
      unwrap(
        api.GET('/api/admin/grants', {
          params: { query: { resource_type: 'marketplace_plugin' } },
        }),
      ),
    create: (body: CreateMarketplaceRequest): Promise<Marketplace> =>
      unwrap(api.POST('/api/marketplaces', { body })),
    update: (marketplace_id: string, body: UpdateMarketplaceRequest): Promise<Marketplace> =>
      unwrap(
        api.PATCH('/api/marketplaces/{marketplace_id}', {
          params: { path: { marketplace_id } },
          body,
        }),
      ),
    remove: (marketplace_id: string, purge: boolean): Promise<void> =>
      unwrap(
        api.DELETE('/api/marketplaces/{marketplace_id}', {
          params: { path: { marketplace_id }, query: { purge } },
        }),
      ),
    sync: (marketplace_id: string): Promise<MarketplaceSyncResult> =>
      unwrap(
        api.POST('/api/marketplaces/{marketplace_id}/sync', {
          params: { path: { marketplace_id } },
        }),
      ),
    disable: (
      marketplace_id: string,
      plugin_name: string,
      revoke_grants: boolean,
    ): Promise<AdminDisableResponse> =>
      unwrap(
        api.POST('/api/marketplaces/{marketplace_id}/plugins/{plugin_name}/disable', {
          params: { path: { marketplace_id, plugin_name } },
          body: revoke_grants ? { revoke_grants: true } : null,
        }),
      ),
    enable: (marketplace_id: string, plugin_name: string): Promise<AdminDisableResponse> =>
      unwrap(
        api.POST('/api/marketplaces/{marketplace_id}/plugins/{plugin_name}/enable', {
          params: { path: { marketplace_id, plugin_name } },
        }),
      ),
  }
}

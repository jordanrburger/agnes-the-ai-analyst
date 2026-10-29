import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import { toView } from './model'
import type {
  FleaViewer,
  InnerDetail,
  MarketplaceDetail,
  MarketplaceTarget,
  PluginDetail,
} from './types'

export function detailQueryKey(target: MarketplaceTarget) {
  return target.source === 'curated'
    ? [
        'marketplace-detail',
        'curated',
        target.marketplaceId,
        target.pluginName,
        target.inner ?? null,
      ]
    : ['marketplace-detail', 'flea', target.entityId, target.inner ?? null]
}

export function marketplaceDetailApi(api: ApiClient) {
  const plugin = (target: MarketplaceTarget): Promise<PluginDetail> =>
    target.source === 'curated'
      ? unwrap(
          api.GET('/api/marketplace/curated/{marketplace_id}/{plugin_name}', {
            params: {
              path: { marketplace_id: target.marketplaceId, plugin_name: target.pluginName },
            },
          }),
        )
      : unwrap(
          api.GET('/api/marketplace/flea/{entity_id}/detail', {
            params: { path: { entity_id: target.entityId } },
          }),
        )

  const inner = (target: MarketplaceTarget): Promise<InnerDetail> => {
    const ref = target.inner!
    if (target.source === 'curated') {
      const path = {
        marketplace_id: target.marketplaceId,
        plugin_name: target.pluginName,
      }
      return ref.kind === 'skill'
        ? unwrap(
            api.GET('/api/marketplace/curated/{marketplace_id}/{plugin_name}/skill/{skill_name}', {
              params: { path: { ...path, skill_name: ref.name } },
            }),
          )
        : unwrap(
            api.GET('/api/marketplace/curated/{marketplace_id}/{plugin_name}/agent/{agent_name}', {
              params: { path: { ...path, agent_name: ref.name } },
            }),
          )
    }
    return ref.kind === 'skill'
      ? unwrap(
          api.GET('/api/marketplace/flea/{entity_id}/skill/{skill_name}', {
            params: { path: { entity_id: target.entityId, skill_name: ref.name } },
          }),
        )
      : unwrap(
          api.GET('/api/marketplace/flea/{entity_id}/agent/{agent_name}', {
            params: { path: { entity_id: target.entityId, agent_name: ref.name } },
          }),
        )
  }

  const viewer = (entityId: string): Promise<FleaViewer> =>
    unwrap(
      api.GET('/api/marketplace/flea/{entity_id}/viewer', {
        params: { path: { entity_id: entityId } },
      }),
    )

  return {
    async get(target: MarketplaceTarget): Promise<MarketplaceDetail> {
      const flea = target.source === 'flea' ? viewer(target.entityId) : Promise.resolve(null)
      if (target.inner) {
        const [detail, fleaViewer] = await Promise.all([inner(target), flea])
        return { view: toView({ target, inner: detail, viewer: fleaViewer }), viewer: fleaViewer }
      }
      const [detail, fleaViewer] = await Promise.all([plugin(target), flea])
      return { view: toView({ target, plugin: detail, viewer: fleaViewer }), viewer: fleaViewer }
    },

    async install(target: MarketplaceTarget, add: boolean): Promise<void> {
      if (target.source === 'curated') {
        const params = {
          params: {
            path: { marketplace_id: target.marketplaceId, plugin_name: target.pluginName },
          },
        }
        await (add
          ? unwrap(
              api.POST('/api/marketplace/curated/{marketplace_id}/{plugin_name}/install', params),
            )
          : unwrap(
              api.DELETE('/api/marketplace/curated/{marketplace_id}/{plugin_name}/install', params),
            ))
        return
      }
      const params = { params: { path: { entity_id: target.entityId } } }
      await (add
        ? unwrap(api.POST('/api/store/entities/{entity_id}/install', params))
        : unwrap(api.DELETE('/api/store/entities/{entity_id}/install', params)))
    },

    remove: (entityId: string, hard: boolean) =>
      unwrap(
        api.DELETE('/api/store/entities/{entity_id}', {
          params: { path: { entity_id: entityId }, query: hard ? { hard: true } : {} },
        }),
      ),

    restore: (entityId: string, versionNo: number) =>
      unwrap(
        api.POST('/api/store/entities/{entity_id}/versions/{version_no}/restore', {
          params: { path: { entity_id: entityId, version_no: versionNo } },
        }),
      ),

    setVerification: (
      entityId: string,
      state: 'verified' | 'changes_requested' | 'none',
      note: string | null,
    ) =>
      unwrap(
        api.PUT('/api/store/entities/{entity_id}/verification', {
          params: { path: { entity_id: entityId } },
          body: { verification_state: state, note },
        }),
      ),

    requestVerification: (entityId: string) =>
      unwrap(
        api.POST('/api/store/entities/{entity_id}/verification/request', {
          params: { path: { entity_id: entityId } },
        }),
      ),
  }
}

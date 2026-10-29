import type { ApiClient } from '../../api/client'
import type { components } from '../../api/schema'
import { ApiError, unwrap } from '../../api/errors'
import {
  groupConnections,
  mergeMarketplace,
  purchasedConnections,
  type AgentCredential,
  type Connection,
  type MarketplaceItem,
  type MyConnection,
  type Toolset,
  type WalletAccess,
} from './ingredients'

type AccessList = components['schemas']['AccessList']
type ItemList = components['schemas']['ItemListResponse']

interface MarketplaceTab {
  items: MarketplaceItem[]
  complete: boolean
}

export interface Marketplace {
  items: MarketplaceItem[]
  complete: boolean
}

const MARKETPLACE_PAGE_SIZE = 100
const MARKETPLACE_PAGES = 50

const WALLET_PAGES = 25

export function ingredientsApi(api: ApiClient) {
  const marketplacePage = (tab: 'curated' | 'flea', page: number): Promise<ItemList> =>
    unwrap(
      api.GET('/api/marketplace/items', {
        params: { query: { tab, page, page_size: MARKETPLACE_PAGE_SIZE } },
      }),
    )

  const marketplaceTab = async (tab: 'curated' | 'flea'): Promise<MarketplaceTab | null> => {
    const first = await marketplacePage(tab, 1).catch(() => null)
    if (!first) return null
    const pages = Math.min(MARKETPLACE_PAGES, Math.ceil(first.total / MARKETPLACE_PAGE_SIZE))
    const rest = await Promise.allSettled(
      Array.from({ length: Math.max(0, pages - 1) }, (_, index) => marketplacePage(tab, index + 2)),
    )
    const loaded = rest.flatMap((page) => (page.status === 'fulfilled' ? [page.value] : []))
    return {
      items: [first, ...loaded].flatMap((page) => page.items),
      complete: loaded.length === rest.length,
    }
  }

  const walletAccesses = async (): Promise<WalletAccess[]> => {
    const seen: WalletAccess[] = []
    let offset: number | null | undefined = 0
    for (let page = 0; page < WALLET_PAGES && offset !== null && offset !== undefined; page += 1) {
      const result: AccessList | null = await unwrap(
        api.GET('/api/v1/wallet/access', { params: { query: { limit: 200, offset } } }),
      ).catch(() => null)
      if (!result) break
      seen.push(...result.accesses)
      offset = result.next_offset
    }
    return seen
  }

  const credentialPath = (agentId: string, sourceId: string) => ({
    params: { path: { agent_id: agentId, kind: 'mcp_source', ref: sourceId } },
  })

  return {
    marketplace: async (): Promise<Marketplace> => {
      const [curated, community] = await Promise.all([
        marketplaceTab('curated'),
        marketplaceTab('flea'),
      ])
      const merged = mergeMarketplace(curated?.items ?? null, community?.items ?? null)
      if (merged === null) throw new Error('marketplace unavailable')
      return {
        items: merged,
        complete: curated?.complete !== false && community?.complete !== false,
      }
    },
    connections: async (): Promise<Connection[]> => {
      const [tools, accesses] = await Promise.all([
        unwrap(api.GET('/api/mcp/passthrough/tools')),
        walletAccesses().catch(() => []),
      ])
      return groupConnections(tools, purchasedConnections(accesses))
    },
    myConnections: (): Promise<MyConnection[]> =>
      unwrap(api.GET('/api/me/connections')).then((response) => response.sources),
    credentials: async (agentId: string): Promise<AgentCredential[]> => {
      const response = await unwrap(
        api.GET('/api/v1/agents/{agent_id}/credentials', {
          params: { path: { agent_id: agentId } },
        }),
      )
      return response.data.filter((row) => row.kind === 'mcp_source')
    },
    saveCredential: (agentId: string, sourceId: string, value: string) =>
      unwrap(
        api.PUT('/api/v1/agents/{agent_id}/credentials/{kind}/{ref}', {
          ...credentialPath(agentId, sourceId),
          body: { value },
        }),
      ),
    deleteCredential: (agentId: string, sourceId: string): Promise<void> =>
      unwrap(
        api.DELETE(
          '/api/v1/agents/{agent_id}/credentials/{kind}/{ref}',
          credentialPath(agentId, sourceId),
        ),
      )
        .then(() => undefined)
        .catch((failure: unknown) => {
          if (failure instanceof ApiError && failure.status === 404) return
          throw failure
        }),
    toolset: (agentId: string): Promise<Toolset> =>
      unwrap(api.GET('/api/v1/agents/{slug}/tools', { params: { path: { slug: agentId } } })),
  }
}

export type IngredientsApi = ReturnType<typeof ingredientsApi>

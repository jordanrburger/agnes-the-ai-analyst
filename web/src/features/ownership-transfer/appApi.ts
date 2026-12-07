import type { QueryClient } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type AppOffer = components['schemas']['DataAppOwnershipOffer']
export type AppOfferCreate = components['schemas']['OfferCreate']

export const APP_TRANSFER_KEYS = {
  app: (slug: string) => ['app-ownership-offer', 'app', slug] as const,
  incoming: ['app-ownership-offer', 'incoming'] as const,
}

export const appTransferApi = (api: ApiClient) => ({
  offer: (slug: string, body: AppOfferCreate): Promise<AppOffer> =>
    unwrap(
      api.POST('/api/data-apps/{slug}/ownership-offers', {
        params: { path: { slug } },
        body,
      }),
    ),
  searchPeople: async (q: string) =>
    (
      await unwrap(
        api.GET('/api/data-app-ownership-offers/people', { params: { query: { q, limit: 10 } } }),
      )
    ).data,
  forApp: (slug: string): Promise<AppOffer | null> =>
    unwrap(api.GET('/api/data-apps/{slug}/ownership-offers', { params: { path: { slug } } })).then(
      (offers) => (offers as AppOffer[])[0] ?? null,
    ),
  incoming: async (): Promise<AppOffer[]> =>
    (
      await unwrap(
        api.GET('/api/data-app-ownership-offers', {
          params: { query: { direction: 'incoming', limit: 50 } },
        }),
      )
    ).data,
  accept: (offerId: string, confirmOwnerDataAccess: boolean): Promise<AppOffer> =>
    unwrap(
      api.POST('/api/data-app-ownership-offers/{offer_id}/accept', {
        params: { path: { offer_id: offerId } },
        body: { confirm_owner_data_access: confirmOwnerDataAccess },
      }),
    ),
  decline: (offerId: string): Promise<AppOffer> =>
    unwrap(
      api.POST('/api/data-app-ownership-offers/{offer_id}/decline', {
        params: { path: { offer_id: offerId } },
      }),
    ),
  cancel: (offerId: string): Promise<AppOffer> =>
    unwrap(
      api.POST('/api/data-app-ownership-offers/{offer_id}/cancel', {
        params: { path: { offer_id: offerId } },
      }),
    ),
})

export type AppTransferApi = ReturnType<typeof appTransferApi>

export function invalidateAppTransfer(queryClient: QueryClient, slug?: string | null): void {
  void queryClient.invalidateQueries({ queryKey: ['app-ownership-offer'] })
  void queryClient.invalidateQueries({ queryKey: ['data-apps'] })
  void queryClient.invalidateQueries({ queryKey: ['notifications'] })
  if (slug) void queryClient.invalidateQueries({ queryKey: ['data-app', slug] })
}

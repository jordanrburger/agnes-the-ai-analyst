import type { QueryClient } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type OwnershipOffer = components['schemas']['OwnershipTransfer']
export type OwnershipOfferPerson = components['schemas']['OwnershipTransferPerson']
export type OwnershipOfferCreate = components['schemas']['OwnershipTransferCreate']

export const TRANSFER_KEYS = {
  offer: (transferId: string) => ['ownership-transfer', transferId] as const,
  artifact: (artifactId: string) => ['ownership-transfer', 'artifact', artifactId] as const,
  mine: ['ownership-transfer', 'mine'] as const,
}

export const personName = (person: OwnershipOfferPerson): string =>
  person.name?.trim() || person.email || 'Someone'

export const firstName = (person: Pick<OwnershipOfferPerson, 'name' | 'email'>): string =>
  person.name?.trim().split(/\s+/)[0] || person.email || 'Someone'

export const ownershipTransferApi = (api: ApiClient) => ({
  offer: (artifactId: string, body: OwnershipOfferCreate): Promise<OwnershipOffer> =>
    unwrap(
      api.POST('/api/artifacts/{artifact_id}/ownership-transfer', {
        params: { path: { artifact_id: artifactId } },
        body,
      }),
    ),
  get: (transferId: string): Promise<OwnershipOffer> =>
    unwrap(
      api.GET('/api/artifact-ownership-transfers/{transfer_id}', {
        params: { path: { transfer_id: transferId } },
      }),
    ),
  accept: (transferId: string): Promise<OwnershipOffer> =>
    unwrap(
      api.POST('/api/artifact-ownership-transfers/{transfer_id}/accept', {
        params: { path: { transfer_id: transferId } },
      }),
    ),
  decline: (transferId: string): Promise<OwnershipOffer> =>
    unwrap(
      api.POST('/api/artifact-ownership-transfers/{transfer_id}/decline', {
        params: { path: { transfer_id: transferId } },
      }),
    ),
  cancel: (transferId: string): Promise<OwnershipOffer> =>
    unwrap(
      api.POST('/api/artifact-ownership-transfers/{transfer_id}/cancel', {
        params: { path: { transfer_id: transferId } },
      }),
    ),
})

export type OwnershipTransferApi = ReturnType<typeof ownershipTransferApi>

export function invalidateTransfer(queryClient: QueryClient, artifactId: string): void {
  void queryClient.invalidateQueries({ queryKey: ['artifact-detail', artifactId] })
  void queryClient.invalidateQueries({ queryKey: ['artifact-viewer', artifactId] })
  void queryClient.invalidateQueries({ queryKey: ['ownership-transfer'] })
  void queryClient.invalidateQueries({ queryKey: ['notifications'] })
}

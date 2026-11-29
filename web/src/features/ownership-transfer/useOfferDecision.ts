import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import { invalidateTransfer, ownershipTransferApi, type OwnershipOffer } from './api'
import { isClosed, transferError } from './errors'

export type OfferDecision = 'accept' | 'decline'

export function useOfferDecision(api: ApiClient, artifactId: string) {
  const client = useMemo(() => ownershipTransferApi(api), [api])
  const queryClient = useQueryClient()
  const mutation = useMutation<
    OwnershipOffer,
    Error,
    { transferId: string; decision: OfferDecision }
  >({
    meta: { success: { inPlace: true } },
    mutationFn: ({ transferId, decision }) =>
      decision === 'accept' ? client.accept(transferId) : client.decline(transferId),
    onSuccess: () => invalidateTransfer(queryClient, artifactId),
    onError: (error) => {
      if (isClosed(error)) invalidateTransfer(queryClient, artifactId)
    },
  })
  return {
    decide: (transferId: string, decision: OfferDecision) =>
      mutation.mutate({ transferId, decision }),
    pending: mutation.isPending,
    decision: mutation.variables?.decision,
    settled: mutation.isSuccess ? mutation.data : null,
    error: mutation.error ? transferError(mutation.error) : undefined,
  }
}

export function settledText(offer: OwnershipOffer): string {
  if (offer.status === 'accepted') return 'You are now the owner of this artifact.'
  if (offer.status === 'declined') return 'You declined the offer. The current owner is told.'
  return 'This offer is no longer open.'
}

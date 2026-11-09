import { matchesAllTerms } from '../../patterns'
import type { ConnectionOffer } from './api'

export type PickTarget = { sourceId: string } | { service: string }

export const offersMatching = (
  offers: readonly ConnectionOffer[],
  query: string,
): ConnectionOffer[] => offers.filter((offer) => matchesAllTerms(offer.name, query))

export const unlistedService = (
  offers: readonly ConnectionOffer[],
  query: string,
): string | null => {
  const name = query.trim()
  return name && offersMatching(offers, name).length === 0 ? name : null
}

export const offerTarget = (offer: ConnectionOffer): PickTarget => ({ sourceId: offer.source_id })

export const serviceTarget = (service: string): PickTarget => ({ service })

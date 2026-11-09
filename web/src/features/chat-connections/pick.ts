import { matchesAllTerms } from '../../patterns'
import type { ConnectionOffer } from './api'

export type PickTarget = { sourceId: string } | { service: string }

const serviceWords = (text: string) =>
  text.toLowerCase().replace(/[-_]/g, ' ').split(/\s+/).filter(Boolean).join(' ')

const namedBy = (offer: ConnectionOffer, query: string) => {
  const needle = serviceWords(query)
  const name = offer.name.toLowerCase()
  return Boolean(needle) && (needle.includes(name) || name.includes(needle))
}

export const offersMatching = (
  offers: readonly ConnectionOffer[],
  query: string,
): ConnectionOffer[] =>
  offers.filter((offer) => matchesAllTerms(offer.name, query) || namedBy(offer, query))

export const unlistedService = (
  offers: readonly ConnectionOffer[],
  query: string,
): string | null => {
  const name = query.trim()
  return name && offersMatching(offers, name).length === 0 ? name : null
}

export const offerTarget = (offer: ConnectionOffer): PickTarget => ({ sourceId: offer.source_id })

export const serviceTarget = (service: string): PickTarget => ({ service })

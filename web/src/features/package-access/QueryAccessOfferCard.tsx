import { useQuery } from '@tanstack/react-query'
import { packageAccessCardKey, type PackageAccessClient } from './api'
import type { QueryAccessOffer } from './packageAccessCardResult'
import { PackageAccessOfferCard } from './PackageAccessOfferCard'

export function QueryAccessOfferCard({
  offer,
  client,
}: {
  offer: QueryAccessOffer
  client: PackageAccessClient
}) {
  const ids = offer.tables.join(',')
  const card = useQuery({
    queryKey: packageAccessCardKey(offer.slug, ids),
    queryFn: () => client.card(offer.slug, ids),
    retry: false,
  })
  const data = card.data
  if (!data || data.kind === 'nothing_restricted' || data.kind === 'link_only') return null
  return <PackageAccessOfferCard card={data} client={client} />
}

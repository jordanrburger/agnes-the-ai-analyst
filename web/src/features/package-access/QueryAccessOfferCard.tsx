import { useQuery } from '@tanstack/react-query'
import { AppLink, ChatCard, ChatCardActions, ChatCardHead, StateView } from '../../patterns'
import { packageAccessCardKey, tablesParam, type PackageAccessClient } from './api'
import type { QueryAccessOffer } from './packageAccessCardResult'
import { PackageAccessOfferCard } from './PackageAccessOfferCard'

const packagePath = (slug: string) => `/catalog/p/${encodeURIComponent(slug)}`

function RestrictedLine({ offer }: { offer: QueryAccessOffer }) {
  return (
    <ChatCard label={`Restricted tables: ${offer.name}`}>
      <ChatCardHead title="Restricted for you" sub={`${offer.name} · ${offer.tables.join(', ')}`} />
      <ChatCardActions>
        <AppLink href={packagePath(offer.slug)} className="tw:text-sm">
          Open the package page to request access
        </AppLink>
      </ChatCardActions>
    </ChatCard>
  )
}

export function QueryAccessOfferCard({
  offer,
  client,
}: {
  offer: QueryAccessOffer
  client: PackageAccessClient
}) {
  const ids = tablesParam(offer.tables)
  const card = useQuery({
    queryKey: packageAccessCardKey(offer.slug, ids),
    queryFn: () => client.card(offer.slug, ids),
    retry: false,
  })
  if (card.isPending) return <StateView state="loading" message="Checking your access…" />
  if (!card.data || card.data.kind === 'link_only') return <RestrictedLine offer={offer} />
  if (card.data.kind === 'nothing_restricted') return null
  return <PackageAccessOfferCard card={card.data} client={client} />
}

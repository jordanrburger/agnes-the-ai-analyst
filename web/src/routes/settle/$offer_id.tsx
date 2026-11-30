import { createFileRoute } from '@tanstack/react-router'
import type { DecisionOfferEnvelope } from '../../features/chat/decisionOfferApi'
import { useSettlePage } from '../../features/settle/useSettlePage'
import { DetailPage } from '../../patterns'

export const Route = createFileRoute('/settle/$offer_id')({
  remountDeps: ({ params }) => params.offer_id,
  component: SettleOfferRoute,
})

function SettleOfferRoute() {
  const { offer_id } = Route.useParams()
  const { api } = Route.useRouteContext()
  const page = useSettlePage(api, { offerId: offer_id })
  return <DetailPage<DecisionOfferEnvelope> {...page} />
}

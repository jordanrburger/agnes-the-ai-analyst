import { createFileRoute } from '@tanstack/react-router'
import type { DecisionOfferEnvelope } from '../../../features/chat/decisionOfferApi'
import { useSettlePage } from '../../../features/settle/useSettlePage'
import { DetailPage } from '../../../patterns'

export const Route = createFileRoute('/settle/item/$item_id')({
  remountDeps: ({ params }) => params.item_id,
  component: SettleItemRoute,
})

function SettleItemRoute() {
  const { item_id } = Route.useParams()
  const { api } = Route.useRouteContext()
  const page = useSettlePage(api, { itemId: item_id })
  return <DetailPage<DecisionOfferEnvelope> {...page} />
}

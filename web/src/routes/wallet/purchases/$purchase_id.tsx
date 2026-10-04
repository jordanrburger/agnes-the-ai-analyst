import { useQuery } from '@tanstack/react-query'
import { createFileRoute } from '@tanstack/react-router'
import { useEffect } from 'react'
import { containmentSection } from '../../../features/wallet/purchase-detail/PurchaseContainment'
import {
  purchaseDetailApi,
  purchaseDetailKeys,
  type PurchaseDetail,
} from '../../../features/wallet/purchase-detail/api'
import {
  mainSections,
  purchaseTitle,
  summarySection,
} from '../../../features/wallet/purchase-detail/sections'
import { useWalletShell } from '../../../features/wallet/shell/useWalletShell'
import { DetailPage, StateView } from '../../../patterns'

export const Route = createFileRoute('/wallet/purchases/$purchase_id')({
  component: WalletPurchaseRoute,
})

function WalletPurchaseRoute() {
  const { purchase_id } = Route.useParams()
  const { api, bootstrap } = Route.useRouteContext()
  const shell = useWalletShell('purchases')
  const canControl = shell.overview.data?.can_control === true
  const query = useQuery({
    queryKey: purchaseDetailKeys.get(purchase_id),
    queryFn: () => purchaseDetailApi(api).get(purchase_id),
  })

  useEffect(() => {
    if (query.data)
      document.title = `${purchaseTitle(query.data)} — Agent Wallet — ${bootstrap.instance.name}`
  }, [query.data, bootstrap.instance.name])

  return (
    <DetailPage<PurchaseDetail>
      query={query}
      header={(purchase) => ({
        ...shell.header,
        eyebrow: 'Wallet Purchase',
        title: purchaseTitle(purchase),
        back: { href: '/wallet/purchases', label: 'Purchases' },
      })}
      notes={() => shell.notice}
      sections={mainSections}
      aside={(purchase) =>
        canControl
          ? [summarySection(purchase), containmentSection(purchase)]
          : [summarySection(purchase)]
      }
      loading={<StateView state="loading" message="Loading purchase…" />}
      failed={<StateView state="failed" message="Failed to load this purchase." />}
      notFound={<StateView state="not_found" message="This purchase does not exist" />}
    >
      {shell.toasts}
    </DetailPage>
  )
}

import { createFileRoute } from '@tanstack/react-router'
import { useMemo } from 'react'
import { ToastStack, useToasts } from '../../../components/Toaster'
import { purchasesApi } from '../../../features/wallet/api/purchases'
import { PurchasesPanel } from '../../../features/wallet/purchases/PurchasesPanel'
import { walletHeader } from '../../../features/wallet/shell/header'
import { WalletBanners } from '../../../features/wallet/shell/WalletBanners'
import { WalletNav } from '../../../features/wallet/shell/WalletNav'
import { useWalletOverview } from '../../../features/wallet/shell/useWalletOverview'
import { IndexPage } from '../../../patterns'

export const Route = createFileRoute('/wallet/purchases/')({
  component: WalletPurchasesRoute,
})

function WalletPurchasesRoute() {
  const { api } = Route.useRouteContext()
  const client = useMemo(() => purchasesApi(api), [api])
  const overview = useWalletOverview()
  const { toasts, toast } = useToasts()

  return (
    <IndexPage
      header={walletHeader('purchases')}
      tabs={<WalletNav current="purchases" />}
      notice={<WalletBanners overview={overview.data} toast={toast} />}
      sections={<PurchasesPanel client={client} />}
    >
      <ToastStack toasts={toasts} />
    </IndexPage>
  )
}

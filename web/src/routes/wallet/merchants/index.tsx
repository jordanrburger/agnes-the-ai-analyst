import { createFileRoute } from '@tanstack/react-router'
import { useMemo } from 'react'
import { ToastStack, useToasts } from '../../../components/Toaster'
import { merchantsApi } from '../../../features/wallet/api/merchants'
import { MerchantsPanel } from '../../../features/wallet/merchants/MerchantsPanel'
import { walletHeader } from '../../../features/wallet/shell/header'
import { WalletBanners } from '../../../features/wallet/shell/WalletBanners'
import { WalletNav } from '../../../features/wallet/shell/WalletNav'
import { useWalletOverview } from '../../../features/wallet/shell/useWalletOverview'
import { IndexPage } from '../../../patterns'

export const Route = createFileRoute('/wallet/merchants/')({
  component: WalletMerchantsRoute,
})

function WalletMerchantsRoute() {
  const { api } = Route.useRouteContext()
  const client = useMemo(() => merchantsApi(api), [api])
  const overview = useWalletOverview()
  const { toasts, toast } = useToasts()

  return (
    <IndexPage
      header={walletHeader('merchants')}
      tabs={<WalletNav current="merchants" />}
      notice={<WalletBanners overview={overview.data} toast={toast} />}
      sections={<MerchantsPanel client={client} toast={toast} />}
    >
      <ToastStack toasts={toasts} />
    </IndexPage>
  )
}

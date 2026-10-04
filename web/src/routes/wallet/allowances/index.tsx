import { createFileRoute } from '@tanstack/react-router'
import { useMemo } from 'react'
import { ToastStack, useToasts } from '../../../components/Toaster'
import { allowancesApi } from '../../../features/wallet/api/allowances'
import { AllowancesPanel } from '../../../features/wallet/allowances/AllowancesPanel'
import { walletHeader } from '../../../features/wallet/shell/header'
import { WalletBanners } from '../../../features/wallet/shell/WalletBanners'
import { WalletNav } from '../../../features/wallet/shell/WalletNav'
import { useWalletOverview } from '../../../features/wallet/shell/useWalletOverview'
import { IndexPage } from '../../../patterns'

export const Route = createFileRoute('/wallet/allowances/')({
  component: WalletAllowancesRoute,
})

function WalletAllowancesRoute() {
  const { api } = Route.useRouteContext()
  const client = useMemo(() => allowancesApi(api), [api])
  const overview = useWalletOverview()
  const { toasts, toast } = useToasts()

  return (
    <IndexPage
      header={walletHeader('allowances')}
      tabs={<WalletNav current="allowances" />}
      notice={<WalletBanners overview={overview.data} toast={toast} />}
      sections={<AllowancesPanel client={client} toast={toast} />}
    >
      <ToastStack toasts={toasts} />
    </IndexPage>
  )
}

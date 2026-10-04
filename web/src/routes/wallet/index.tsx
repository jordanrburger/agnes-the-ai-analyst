import { createFileRoute } from '@tanstack/react-router'
import { ToastStack, useToasts } from '../../components/Toaster'
import { OverviewPanel } from '../../features/wallet/overview/OverviewPanel'
import { walletHeader } from '../../features/wallet/shell/header'
import { WalletBanners } from '../../features/wallet/shell/WalletBanners'
import { WalletNav } from '../../features/wallet/shell/WalletNav'
import { useWalletOverview } from '../../features/wallet/shell/useWalletOverview'
import { IndexPage } from '../../patterns'

export const Route = createFileRoute('/wallet/')({
  component: WalletOverviewRoute,
})

function WalletOverviewRoute() {
  const overview = useWalletOverview()
  const { toasts, toast } = useToasts()

  return (
    <IndexPage
      header={walletHeader('overview')}
      tabs={<WalletNav current="overview" />}
      notice={<WalletBanners overview={overview.data} toast={toast} />}
      sections={<OverviewPanel overview={overview} toast={toast} />}
    >
      <ToastStack toasts={toasts} />
    </IndexPage>
  )
}

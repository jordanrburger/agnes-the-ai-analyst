import { createFileRoute } from '@tanstack/react-router'
import { useMemo } from 'react'
import { ToastStack, useToasts } from '../../components/Toaster'
import { noticesApi } from '../../features/wallet/api/notices'
import { NoticesPanel } from '../../features/wallet/notices/NoticesPanel'
import { walletHeader } from '../../features/wallet/shell/header'
import { WalletBanners } from '../../features/wallet/shell/WalletBanners'
import { WalletNav } from '../../features/wallet/shell/WalletNav'
import { useWalletOverview } from '../../features/wallet/shell/useWalletOverview'
import { IndexPage } from '../../patterns'

export const Route = createFileRoute('/wallet/notices')({
  component: WalletNoticesRoute,
})

function WalletNoticesRoute() {
  const { api } = Route.useRouteContext()
  const client = useMemo(() => noticesApi(api), [api])
  const overview = useWalletOverview()
  const { toasts, toast } = useToasts()

  return (
    <IndexPage
      header={walletHeader('notices')}
      tabs={<WalletNav current="notices" />}
      notice={<WalletBanners overview={overview.data} toast={toast} />}
      sections={<NoticesPanel client={client} />}
    >
      <ToastStack toasts={toasts} />
    </IndexPage>
  )
}

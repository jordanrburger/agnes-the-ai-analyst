import { createFileRoute } from '@tanstack/react-router'
import { useMemo } from 'react'
import { ToastStack, useToasts } from '../../components/Toaster'
import { controlsApi } from '../../features/wallet/api/controls'
import { SecurityPanel } from '../../features/wallet/settings/SecurityPanel'
import { walletHeader } from '../../features/wallet/shell/header'
import { WalletBanners } from '../../features/wallet/shell/WalletBanners'
import { WalletNav } from '../../features/wallet/shell/WalletNav'
import { useWalletOverview } from '../../features/wallet/shell/useWalletOverview'
import { IndexPage } from '../../patterns'

export const Route = createFileRoute('/wallet/settings')({
  component: WalletSettingsRoute,
})

function WalletSettingsRoute() {
  const { api } = Route.useRouteContext()
  const client = useMemo(() => controlsApi(api), [api])
  const overview = useWalletOverview()
  const { toasts, toast } = useToasts()

  return (
    <IndexPage
      header={walletHeader('settings')}
      tabs={<WalletNav current="settings" />}
      notice={<WalletBanners overview={overview.data} toast={toast} />}
      sections={<SecurityPanel client={client} overview={overview} toast={toast} />}
    >
      <ToastStack toasts={toasts} />
    </IndexPage>
  )
}

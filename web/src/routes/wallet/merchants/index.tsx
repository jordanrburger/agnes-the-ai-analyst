import { createFileRoute } from '@tanstack/react-router'
import { useMemo } from 'react'
import { merchantsApi } from '../../../features/wallet/api/merchants'
import { MerchantsPanel } from '../../../features/wallet/merchants/MerchantsPanel'
import { useWalletShell } from '../../../features/wallet/shell/useWalletShell'
import { IndexPage } from '../../../patterns'

export const Route = createFileRoute('/wallet/merchants/')({
  component: WalletMerchantsRoute,
})

function WalletMerchantsRoute() {
  const { api } = Route.useRouteContext()
  const client = useMemo(() => merchantsApi(api), [api])
  const shell = useWalletShell('merchants')

  return (
    <IndexPage
      header={shell.header}
      tabs={shell.tabs}
      notice={shell.notice}
      sections={<MerchantsPanel client={client} toast={shell.toast} />}
    >
      {shell.toasts}
    </IndexPage>
  )
}

import { createFileRoute } from '@tanstack/react-router'
import { useMemo } from 'react'
import { purchasesApi } from '../../../features/wallet/api/purchases'
import { PurchasesPanel } from '../../../features/wallet/purchases/PurchasesPanel'
import { useWalletShell } from '../../../features/wallet/shell/useWalletShell'
import { IndexPage } from '../../../patterns'

export const Route = createFileRoute('/wallet/purchases/')({
  component: WalletPurchasesRoute,
})

function WalletPurchasesRoute() {
  const { api } = Route.useRouteContext()
  const client = useMemo(() => purchasesApi(api), [api])
  const shell = useWalletShell('purchases')

  return (
    <IndexPage
      header={shell.header}
      tabs={shell.tabs}
      notice={shell.notice}
      sections={<PurchasesPanel client={client} />}
    >
      {shell.toasts}
    </IndexPage>
  )
}

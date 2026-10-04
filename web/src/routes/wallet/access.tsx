import { createFileRoute } from '@tanstack/react-router'
import { useMemo } from 'react'
import { AccessPanel } from '../../features/wallet/AccessPanel'
import { accessApi } from '../../features/wallet/api/access'
import { useWalletShell } from '../../features/wallet/shell/useWalletShell'
import { IndexPage } from '../../patterns'

export const Route = createFileRoute('/wallet/access')({
  component: WalletAccessRoute,
})

function WalletAccessRoute() {
  const { api } = Route.useRouteContext()
  const client = useMemo(() => accessApi(api), [api])
  const shell = useWalletShell('access')

  return (
    <IndexPage
      header={shell.header}
      tabs={shell.tabs}
      notice={shell.notice}
      sections={<AccessPanel client={client} toast={shell.toast} />}
    >
      {shell.toasts}
    </IndexPage>
  )
}

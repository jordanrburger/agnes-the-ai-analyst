import { createFileRoute } from '@tanstack/react-router'
import { useMemo } from 'react'
import { allowancesApi } from '../../../features/wallet/api/allowances'
import { AllowancesPanel } from '../../../features/wallet/allowances/AllowancesPanel'
import { useWalletShell } from '../../../features/wallet/shell/useWalletShell'
import { IndexPage } from '../../../patterns'

export const Route = createFileRoute('/wallet/allowances/')({
  component: WalletAllowancesRoute,
})

function WalletAllowancesRoute() {
  const { api } = Route.useRouteContext()
  const client = useMemo(() => allowancesApi(api), [api])
  const shell = useWalletShell('allowances')

  return (
    <IndexPage
      header={shell.header}
      tabs={shell.tabs}
      notice={shell.notice}
      sections={
        <AllowancesPanel
          client={client}
          toast={shell.toast}
          canControl={shell.overview.data?.can_control === true}
        />
      }
    >
      {shell.toasts}
    </IndexPage>
  )
}

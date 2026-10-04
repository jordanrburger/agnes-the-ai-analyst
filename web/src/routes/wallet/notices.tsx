import { createFileRoute } from '@tanstack/react-router'
import { useMemo } from 'react'
import { noticesApi } from '../../features/wallet/api/notices'
import { NoticesPanel } from '../../features/wallet/notices/NoticesPanel'
import { useWalletShell } from '../../features/wallet/shell/useWalletShell'
import { IndexPage } from '../../patterns'

export const Route = createFileRoute('/wallet/notices')({
  component: WalletNoticesRoute,
})

function WalletNoticesRoute() {
  const { api } = Route.useRouteContext()
  const client = useMemo(() => noticesApi(api), [api])
  const shell = useWalletShell('notices')

  return (
    <IndexPage
      header={shell.header}
      tabs={shell.tabs}
      notice={shell.notice}
      sections={<NoticesPanel client={client} />}
    >
      {shell.toasts}
    </IndexPage>
  )
}

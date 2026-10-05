import { createFileRoute } from '@tanstack/react-router'
import { OverviewPanel } from '../../features/wallet/overview/OverviewPanel'
import { useWalletShell } from '../../features/wallet/shell/useWalletShell'
import { IndexPage } from '../../patterns'

export const Route = createFileRoute('/wallet/')({
  component: WalletOverviewRoute,
})

function WalletOverviewRoute() {
  const { bootstrap } = Route.useRouteContext()
  const shell = useWalletShell('overview')

  return (
    <IndexPage
      header={shell.header}
      tabs={shell.tabs}
      notice={shell.notice}
      sections={
        <OverviewPanel overview={shell.overview} canChat={bootstrap.user.can_chat === true} />
      }
    >
      {shell.toasts}
    </IndexPage>
  )
}

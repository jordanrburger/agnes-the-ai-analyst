import { createFileRoute } from '@tanstack/react-router'
import { SecurityPanel } from '../../features/wallet/settings/SecurityPanel'
import { useWalletShell } from '../../features/wallet/shell/useWalletShell'
import { IndexPage } from '../../patterns'

export const Route = createFileRoute('/wallet/settings')({
  component: WalletSettingsRoute,
})

function WalletSettingsRoute() {
  const shell = useWalletShell('settings')

  return (
    <IndexPage
      header={shell.header}
      tabs={shell.tabs}
      notice={shell.notice}
      sections={<SecurityPanel overview={shell.overview} />}
    >
      {shell.toasts}
    </IndexPage>
  )
}

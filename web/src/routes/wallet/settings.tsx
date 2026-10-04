import { createFileRoute } from '@tanstack/react-router'
import { ApiError } from '../../api/errors'
import { OverviewState } from '../../features/wallet/overview/OverviewPanel'
import { AccessSettings } from '../../features/wallet/settings/AccessSettings'
import { FundingSettings } from '../../features/wallet/settings/FundingSettings'
import { NotificationSettings } from '../../features/wallet/settings/NotificationSettings'
import { ReconciliationSettings } from '../../features/wallet/settings/ReconciliationSettings'
import { SecurityPanel } from '../../features/wallet/settings/SecurityPanel'
import { useWalletShell } from '../../features/wallet/shell/useWalletShell'
import { IndexPage, StateView } from '../../patterns'

export const Route = createFileRoute('/wallet/settings')({
  component: WalletSettingsRoute,
})

function WalletSettingsRoute() {
  const shell = useWalletShell('settings')
  const overview = shell.overview.data
  const personalOnly =
    shell.overview.error instanceof ApiError && shell.overview.error.status === 403

  if (shell.overview.isPending) return <StateView state="loading" message="Loading…" />

  if (personalOnly)
    return (
      <IndexPage
        header={{
          eyebrow: 'Agent Wallet',
          title: 'Wallet notifications',
          subtitle: 'Your own email preference for the Agent Wallet notices addressed to you.',
        }}
        sections={<NotificationSettings />}
      />
    )

  return (
    <IndexPage
      header={shell.header}
      tabs={shell.tabs}
      notice={shell.notice}
      sections={
        overview ? (
          <div className="tw:flex tw:flex-col tw:gap-4">
            <SecurityPanel overview={overview} />
            <ReconciliationSettings overview={overview} />
            <FundingSettings overview={overview} />
            <NotificationSettings />
            <AccessSettings overview={overview} />
          </div>
        ) : (
          <OverviewState overview={shell.overview} />
        )
      }
    >
      {shell.toasts}
    </IndexPage>
  )
}

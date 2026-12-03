import { createFileRoute, useNavigate } from '@tanstack/react-router'
import { ReconciliationPanel } from '../../features/wallet/reconciliation/ReconciliationPanel'
import {
  effectivePeriod,
  validateReconciliationSearch,
} from '../../features/wallet/reconciliation/period'
import { useWalletShell } from '../../features/wallet/shell/useWalletShell'
import { IndexPage } from '../../patterns'
import { useValidatedSearch } from '../../useValidatedSearch'

export const Route = createFileRoute('/wallet/reconciliation')({
  validateSearch: validateReconciliationSearch,
  component: WalletReconciliationRoute,
})

function WalletReconciliationRoute() {
  const shell = useWalletShell('reconciliation')
  const search = useValidatedSearch(Route)
  const navigate = useNavigate({ from: Route.fullPath })
  const period = effectivePeriod(search)

  return (
    <IndexPage
      header={shell.header}
      tabs={shell.tabs}
      notice={shell.notice}
      sections={
        <ReconciliationPanel
          period={period}
          kind={search.kind}
          onPeriod={(next) =>
            void navigate({ resetScroll: false, search: { ...next, kind: search.kind } })
          }
          onKind={(kind) => void navigate({ search: { ...search, kind }, hash: 'ledger' })}
        />
      }
    ></IndexPage>
  )
}

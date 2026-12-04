import { createFileRoute } from '@tanstack/react-router'
import { useMemo } from 'react'
import { analyzePurchasesPrompt } from '../../../features/wallet/assist/askAgent'
import { AskAgentLink } from '../../../features/wallet/assist/AskAgentLink'
import { fundingUsersApi } from '../../../features/wallet/api/fundingUsers'
import { merchantsApi } from '../../../features/wallet/api/merchants'
import { purchasesApi } from '../../../features/wallet/api/purchases'
import { PurchasesPanel } from '../../../features/wallet/purchases/PurchasesPanel'
import {
  compactSearch,
  validatePurchaseSearch,
  type PurchaseSearch,
} from '../../../features/wallet/purchases/search'
import { useWalletShell } from '../../../features/wallet/shell/useWalletShell'
import { IndexPage } from '../../../patterns'
import { useValidatedSearch } from '../../../useValidatedSearch'

export const Route = createFileRoute('/wallet/purchases/')({
  validateSearch: validatePurchaseSearch,
  component: WalletPurchasesRoute,
})

function WalletPurchasesRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const search = validatePurchaseSearch(useValidatedSearch(Route))
  const navigate = Route.useNavigate()
  const client = useMemo(() => purchasesApi(api), [api])
  const fundingUsers = useMemo(() => fundingUsersApi(api), [api])
  const merchants = useMemo(() => merchantsApi(api), [api])
  const shell = useWalletShell('purchases')
  const onSearch = (next: PurchaseSearch) =>
    void navigate({ resetScroll: false, search: compactSearch(next) })

  return (
    <IndexPage
      header={shell.header}
      tabs={shell.tabs}
      notice={shell.notice}
      sections={
        <PurchasesPanel
          client={client}
          fundingUsers={fundingUsers}
          merchants={merchants}
          search={search}
          onSearch={onSearch}
          assist={
            <AskAgentLink
              prompt={analyzePurchasesPrompt(search, new Date())}
              label="Analyze this data"
              canChat={bootstrap.user.can_chat === true}
              variant="primary"
              size="small"
            />
          }
        />
      }
    ></IndexPage>
  )
}

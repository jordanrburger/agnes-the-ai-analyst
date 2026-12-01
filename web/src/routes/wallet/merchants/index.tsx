import { createFileRoute } from '@tanstack/react-router'
import { useMemo } from 'react'
import { merchantsApi } from '../../../features/wallet/api/merchants'
import { MerchantsPanel } from '../../../features/wallet/merchants/MerchantsPanel'
import {
  validateMerchantSearch,
  type MerchantSearch,
} from '../../../features/wallet/merchants/search'
import { useWalletShell } from '../../../features/wallet/shell/useWalletShell'
import { IndexPage } from '../../../patterns'
import { useValidatedSearch } from '../../../useValidatedSearch'

export const Route = createFileRoute('/wallet/merchants/')({
  validateSearch: validateMerchantSearch,
  component: WalletMerchantsRoute,
})

function WalletMerchantsRoute() {
  const { api } = Route.useRouteContext()
  const search = validateMerchantSearch(useValidatedSearch(Route))
  const navigate = Route.useNavigate()
  const client = useMemo(() => merchantsApi(api), [api])
  const shell = useWalletShell('merchants')
  const onSearch = (next: MerchantSearch) =>
    void navigate({
      resetScroll: false,
      search: validateMerchantSearch({ ...next }),
      replace: true,
    })

  return (
    <IndexPage
      header={shell.header}
      tabs={shell.tabs}
      notice={shell.notice}
      sections={
        <MerchantsPanel
          client={client}
          canControl={shell.overview.data?.can_control === true}
          search={search}
          onSearch={onSearch}
        />
      }
    ></IndexPage>
  )
}

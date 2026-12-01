import { createFileRoute } from '@tanstack/react-router'
import { useMemo } from 'react'
import { fundingUsersApi } from '../../../features/wallet/api/fundingUsers'
import { mandatesApi } from '../../../features/wallet/api/mandates'
import { MandatesPanel } from '../../../features/wallet/mandates/MandatesPanel'
import {
  compactMandateSearch,
  validateMandateSearch,
  type MandateSearch,
} from '../../../features/wallet/mandates/search'
import { useWalletShell } from '../../../features/wallet/shell/useWalletShell'
import { IndexPage } from '../../../patterns'
import { useValidatedSearch } from '../../../useValidatedSearch'

export const Route = createFileRoute('/wallet/mandates/')({
  validateSearch: validateMandateSearch,
  component: WalletMandatesRoute,
})

function WalletMandatesRoute() {
  const { api } = Route.useRouteContext()
  const search = validateMandateSearch(useValidatedSearch(Route))
  const navigate = Route.useNavigate()
  const client = useMemo(() => mandatesApi(api), [api])
  const fundingUsers = useMemo(() => fundingUsersApi(api), [api])
  const shell = useWalletShell('mandates')
  const onSearch = (next: MandateSearch) =>
    void navigate({ resetScroll: false, search: compactMandateSearch(next) })

  return (
    <IndexPage
      header={shell.header}
      tabs={shell.tabs}
      notice={shell.notice}
      sections={
        <MandatesPanel
          client={client}
          fundingUsers={fundingUsers}
          canControl={shell.overview.data?.can_control === true}
          search={search}
          onSearch={onSearch}
          toast={shell.toast}
        />
      }
    ></IndexPage>
  )
}

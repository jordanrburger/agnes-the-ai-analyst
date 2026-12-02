import { createFileRoute } from '@tanstack/react-router'
import { useMemo } from 'react'
import { AccessPanel } from '../../features/wallet/access/AccessPanel'
import { accessApi } from '../../features/wallet/api/access'
import { useWalletShell } from '../../features/wallet/shell/useWalletShell'
import { IndexPage } from '../../patterns'
import { listSearch } from '../../patterns/listState'
import { useValidatedSearch } from '../../useValidatedSearch'

export const Route = createFileRoute('/wallet/access')({
  validateSearch: (raw: Record<string, unknown>): { q?: string } => {
    const { q } = listSearch(raw)
    return q ? { q } : {}
  },
  component: WalletAccessRoute,
})

function WalletAccessRoute() {
  const { api } = Route.useRouteContext()
  const client = useMemo(() => accessApi(api), [api])
  const shell = useWalletShell('access')
  const { q } = useValidatedSearch(Route)

  return (
    <IndexPage
      header={shell.header}
      tabs={shell.tabs}
      notice={shell.notice}
      sections={
        <AccessPanel client={client} canControl={shell.overview.data?.can_control === true} q={q} />
      }
    ></IndexPage>
  )
}

import { createFileRoute } from '@tanstack/react-router'
import { useMemo } from 'react'
import { noticesApi } from '../../features/wallet/api/notices'
import { NoticesPanel } from '../../features/wallet/notices/NoticesPanel'
import { validateNoticeSearch, type NoticeSearch } from '../../features/wallet/notices/search'
import { liveConditions } from '../../features/wallet/shell/WalletBanners'
import { useWalletShell } from '../../features/wallet/shell/useWalletShell'
import { IndexPage } from '../../patterns'
import { useValidatedSearch } from '../../useValidatedSearch'

export const Route = createFileRoute('/wallet/notices')({
  validateSearch: validateNoticeSearch,
  component: WalletNoticesRoute,
})

function WalletNoticesRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const search = validateNoticeSearch(useValidatedSearch(Route))
  const navigate = Route.useNavigate()
  const client = useMemo(() => noticesApi(api), [api])
  const shell = useWalletShell('notices')
  const overview = shell.overview.data
  const onSearch = (next: NoticeSearch) =>
    void navigate({ resetScroll: false, search: validateNoticeSearch({ ...next }) })

  return (
    <IndexPage
      header={shell.header}
      tabs={shell.tabs}
      notice={shell.notice}
      sections={
        <NoticesPanel
          client={client}
          search={search}
          onSearch={onSearch}
          network={overview?.network}
          canChat={bootstrap.user.can_chat === true}
          canManage={overview?.can_manage_notices === true}
          liveCount={overview ? liveConditions(overview).length : undefined}
        />
      }
    ></IndexPage>
  )
}

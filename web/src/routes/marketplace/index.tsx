import { createFileRoute } from '@tanstack/react-router'
import { IndexPage, type IndexPageBase, type IndexPageSingle } from '../../patterns'
import type { Entry } from '../../features/library/types'
import { useLibraryPage } from '../../features/library/LibraryPage'
import { nextSearch, validateSearch, type LibrarySearch } from '../../features/library/state'
import { useValidatedSearch } from '../../useValidatedSearch'

const DESTINATION = { key: 'marketplace', path: '/marketplace', title: 'Marketplace' } as const

export const Route = createFileRoute('/marketplace/')({
  validateSearch,
  component: MarketplaceRoute,
})

function MarketplaceRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const search = useValidatedSearch(Route)
  const navigate = Route.useNavigate()
  const plugins = useLibraryPage({
    surface: 'plugins',
    api,
    search,
    user: { id: bootstrap.user.id ?? '', isAdmin: bootstrap.user.is_admin },
    brand: bootstrap.instance.brand_short ?? bootstrap.instance.brand,
    branded: bootstrap.instance.has_logo ?? false,
    instanceName: bootstrap.instance.name,
    destination: DESTINATION,
    onSearch: (next, options) =>
      void navigate({
        search: (previous: LibrarySearch) => nextSearch(next(previous)),
        replace: !options?.push,
        resetScroll: false,
      }),
  })
  const page = plugins.page as IndexPageBase & IndexPageSingle<Entry>
  return (
    <IndexPage {...page} search={page.search}>
      {plugins.overlays}
    </IndexPage>
  )
}

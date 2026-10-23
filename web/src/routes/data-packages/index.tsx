import { createFileRoute } from '@tanstack/react-router'
import { IndexPage, type IndexPageBase, type IndexPageSingle } from '../../patterns'
import type { Entry } from '../../features/library/types'
import { useLibraryPage } from '../../features/library/LibraryPage'
import { nextSearch, validateSearch, type LibrarySearch } from '../../features/library/state'

export const Route = createFileRoute('/data-packages/')({
  validateSearch,
  component: DataPackagesRoute,
})

function DataPackagesRoute() {
  const { api, bootstrap } = Route.useRouteContext()
  const search = Route.useSearch()
  const navigate = Route.useNavigate()
  const library = useLibraryPage({
    api,
    search,
    user: { id: bootstrap.user.id ?? '', isAdmin: bootstrap.user.is_admin },
    brand: bootstrap.instance.brand_short ?? bootstrap.instance.brand,
    branded: bootstrap.instance.has_logo ?? false,
    instanceName: bootstrap.instance.name,
    destination: { key: 'data_packages', path: '/data-packages', title: 'Data packages' },
    onSearch: (next) =>
      void navigate({
        search: (previous: LibrarySearch) => nextSearch(next(previous)),
        replace: true,
        resetScroll: false,
      }),
  })
  const page = library.page as IndexPageBase & IndexPageSingle<Entry>
  return (
    <IndexPage {...page} search={page.search}>
      {library.overlays}
    </IndexPage>
  )
}

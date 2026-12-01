import { createFileRoute } from '@tanstack/react-router'
import { useMemo, type ReactNode } from 'react'
import { IndexPage, type IndexPageBase, type IndexPageSingle } from '../../patterns'
import type { Entry } from '../../features/library/types'
import { useLibraryPage } from '../../features/library/LibraryPage'
import { nextSearch, validateSearch } from '../../features/library/state'
import type { Entry as ClassicEntry } from '../../features/library-classic/types'
import { useLibraryPage as useClassicLibraryPage } from '../../features/library-classic/LibraryPage'
import {
  nextSearch as classicNextSearch,
  validateSearch as classicValidateSearch,
} from '../../features/library-classic/state'
import { pluginsDestinationOn } from '../../features/library-classic/switch'
import { useValidatedSearch } from '../../useValidatedSearch'

type RouteSearch = Record<string, string | 1 | undefined>

const DESTINATION = {
  key: 'data_packages',
  path: '/data-packages',
  title: 'Data packages',
} as const

function validateRouteSearch(raw: Record<string, unknown>): RouteSearch {
  const out: RouteSearch = {}
  for (const [key, value] of Object.entries(raw)) if (typeof value === 'string') out[key] = value
  if (raw.upload === 1 || raw.upload === '1') out.upload = 1
  return out
}

export const Route = createFileRoute('/data-packages/')({
  validateSearch: validateRouteSearch,
  component: DataPackagesRoute,
})

type DestinationView = {
  page: IndexPageBase & IndexPageSingle<Entry>
  overlays: ReactNode
}

function DataPackagesRoute() {
  const { bootstrap } = Route.useRouteContext()
  const library = (
    pluginsDestinationOn(bootstrap) ? usePluginsEraDestination : useClassicDestination
  )()
  return (
    <IndexPage {...library.page} search={library.page.search}>
      {library.overlays}
    </IndexPage>
  )
}

function usePluginsEraDestination(): DestinationView {
  const { api, bootstrap } = Route.useRouteContext()
  const raw = useValidatedSearch(Route)
  const search = useMemo(() => validateSearch(raw), [raw])
  const navigate = Route.useNavigate()
  const library = useLibraryPage({
    api,
    search,
    user: { id: bootstrap.user.id ?? '', isAdmin: bootstrap.user.is_admin },
    brand: bootstrap.instance.brand_short ?? bootstrap.instance.brand,
    branded: bootstrap.instance.has_logo ?? false,
    instanceName: bootstrap.instance.name,
    destination: DESTINATION,
    onSearch: (next, options) =>
      void navigate({
        search: (previous: RouteSearch) => nextSearch(next(validateSearch(previous))),
        replace: !options?.push,
        resetScroll: false,
      }),
  })
  return { page: library.page as DestinationView['page'], overlays: library.overlays }
}

function useClassicDestination(): DestinationView {
  const { api, bootstrap } = Route.useRouteContext()
  const raw = useValidatedSearch(Route)
  const search = useMemo(() => classicValidateSearch(raw), [raw])
  const navigate = Route.useNavigate()
  const library = useClassicLibraryPage({
    api,
    search,
    user: { id: bootstrap.user.id ?? '', isAdmin: bootstrap.user.is_admin },
    brand: bootstrap.instance.brand_short ?? bootstrap.instance.brand,
    branded: bootstrap.instance.has_logo ?? false,
    instanceName: bootstrap.instance.name,
    destination: DESTINATION,
    onSearch: (next) =>
      void navigate({
        search: (previous: RouteSearch) => classicNextSearch(next(classicValidateSearch(previous))),
        replace: true,
        resetScroll: false,
      }),
  })
  const page = library.page as IndexPageBase & IndexPageSingle<ClassicEntry>
  return { page: page as unknown as DestinationView['page'], overlays: library.overlays }
}

import { createFileRoute } from '@tanstack/react-router'
import { useMemo, type ReactNode } from 'react'
import { IndexPage, type IndexPageBase, type IndexPageSingle } from '../../patterns'
import type { Entry } from '../../features/library/types'
import { useLibraryPage } from '../../features/library/LibraryPage'
import { FACET_PARAMS, nextSearch, validateSearch } from '../../features/library/state'
import type { Entry as ClassicEntry } from '../../features/library-classic/types'
import { useLibraryPage as useClassicLibraryPage } from '../../features/library-classic/LibraryPage'
import {
  nextSearch as classicNextSearch,
  validateSearch as classicValidateSearch,
} from '../../features/library-classic/state'
import { pluginsDestinationOn } from '../../features/library-classic/switch'
import { clearWhenChanged } from '../../patterns/listState'
import { useValidatedSearch } from '../../useValidatedSearch'

type RouteSearch = Record<string, string | 1 | undefined>

const SEARCH_KEYS = new Set<string>([
  'view',
  'v',
  'q',
  'group',
  'order',
  'sel',
  'entity',
  'map',
  'map_q',
  'doc',
  'open',
  'new',
  'section',
  'tab',
  'scope',
  'stack',
  'connected',
  'connect_error',
  'retry',
  ...FACET_PARAMS,
])

function validateRouteSearch(raw: Record<string, unknown>): RouteSearch {
  const out: RouteSearch = {}
  for (const [key, value] of Object.entries(raw))
    if (SEARCH_KEYS.has(key) && typeof value === 'string') out[key] = value
  if (raw.upload === 1 || raw.upload === '1') out.upload = 1
  return out
}

export const Route = createFileRoute('/library/')({
  search: { middlewares: [clearWhenChanged('map', ['map_q'])] },
  validateSearch: validateRouteSearch,
  component: LibraryRoute,
})

type LibraryView = {
  page: IndexPageBase & IndexPageSingle<Entry>
  overlays: ReactNode
}

function LibraryRoute() {
  const { bootstrap } = Route.useRouteContext()
  const library = (pluginsDestinationOn(bootstrap) ? usePluginsEraLibrary : useClassicLibrary)()
  return (
    <IndexPage {...library.page} search={library.page.search}>
      {library.overlays}
    </IndexPage>
  )
}

function usePluginsEraLibrary(): LibraryView {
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
    onSearch: (next, options) =>
      void navigate({
        search: (previous: RouteSearch) => nextSearch(next(validateSearch(previous))),
        replace: !options?.push,
        resetScroll: false,
      }),
  })
  return { page: library.page as LibraryView['page'], overlays: library.overlays }
}

function useClassicLibrary(): LibraryView {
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
    onSearch: (next) =>
      void navigate({
        search: (previous: RouteSearch) => classicNextSearch(next(classicValidateSearch(previous))),
        replace: true,
        resetScroll: false,
      }),
  })
  const page = library.page as IndexPageBase & IndexPageSingle<ClassicEntry>
  return { page: page as unknown as LibraryView['page'], overlays: library.overlays }
}

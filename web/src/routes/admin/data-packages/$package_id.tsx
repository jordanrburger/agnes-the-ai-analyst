import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useEffect } from 'react'
import { DetailPage } from '../../../patterns'
import { StateView } from '../../../patterns/StateView'
import { overviewApi } from '../../../features/data-package-detail/api'
import { packageNotes } from '../../../features/data-package-detail/notes'
import { asideSections, mainSections } from '../../../features/data-package-detail/sections'
import type { OverviewSearch, PackageOverview } from '../../../features/data-package-detail/types'

// The plan's own `validateSearch` sketch says `from?: 'simulate' | 'group'` —
// a typo in the plan, not in the server: app/api/data_packages.py's
// `get_data_package_overview` compares `from_` against `"simulate"` and
// `"access"` only, and app/services/package_overview.py's group-lens link is
// `?from=access&group=<id>` (`resolve_access_group_ctx`'s `back_href`).
//
// The search string is read the way the Jinja handler reads it
// (app/web/router.py `admin_package_detail`), never rejected: an unfamiliar
// `from` means no arrival context, and `user`/`group` count only beside the
// `from` they belong to. A schema that refused an unknown `from` would turn a
// link that used to open the package into a route error. TanStack's default
// parser JSON-decodes each value, so `?group=42` arrives as a number.
function validateSearch(raw: Record<string, unknown>): OverviewSearch {
  const text = (value: unknown) => (value == null ? undefined : String(value))
  const from = text(raw.from)
  if (from === 'simulate') return { from, user: text(raw.user) }
  if (from === 'access') return { from, group: text(raw.group) }
  return {}
}

export const Route = createFileRoute('/admin/data-packages/$package_id')({
  validateSearch,
  component: DataPackageDetailRoute,
})

// One package, end to end — the React twin of admin_package_detail.html (not
// yet served; web/spa-routes.json keeps this route `spa: false` until Task 8
// flips it). Composition mirrors the DetailPage archetype: a header, the four
// `.apg-strip` notes ported to `Note`, a main column (Tables, Sharing) and an
// aside column (At a glance, Appears as).
function DataPackageDetailRoute() {
  const { package_id } = Route.useParams()
  // Normalised again here: the root route validates nothing, so its raw
  // search is merged into this route's and a stray `from=admin` would still
  // reach the request.
  const search = validateSearch(Route.useSearch())
  const { api, bootstrap } = Route.useRouteContext()
  const client = overviewApi(api)

  const query = useQuery({
    queryKey: ['package-overview', package_id, search],
    queryFn: () => client.get(package_id, search),
  })

  // The shell's own <title> is one static string per spa-routes.json entry
  // (app/web/spa.py::render_shell's `spa_title`) — fine for a route with no
  // parameter, but this one names the ENTITY, and the server has no per-id
  // title to hand the shell before React has even fetched it. The legacy
  // Jinja page's own `{% block title %}` is `{{ pkg.name }} — Data —
  // {{ config.INSTANCE_NAME }}`; this is that same format, set once the
  // overview has loaded.
  useEffect(() => {
    if (query.data) {
      document.title = `${query.data.package.name} — Data — ${bootstrap.instance.name}`
    }
  }, [query.data, bootstrap.instance.name])

  return (
    <DetailPage<PackageOverview>
      query={query}
      header={(overview) => ({
        title: overview.package.name,
        subtitle:
          overview.package.description ||
          'No description yet — analysts see this text in their Library.',
        back: overview.preview
          ? {
              href: overview.preview.back_href,
              label: `Back to preview: ${overview.preview.name}`,
            }
          : overview.group
            ? { href: overview.group.back_href, label: `Back to ${overview.group.name}` }
            : { href: '/admin/data-packages', label: 'Packages' },
      })}
      notes={(overview) => packageNotes(overview)}
      sections={mainSections}
      aside={asideSections}
      loading={<StateView state="loading" message="Loading package…" />}
      failed={<StateView state="failed" message="Failed to load this package." />}
      notFound={<StateView state="not_found" message="This package no longer exists." />}
    />
  )
}

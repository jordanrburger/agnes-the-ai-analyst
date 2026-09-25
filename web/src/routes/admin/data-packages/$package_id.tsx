import { createFileRoute } from '@tanstack/react-router'
import { useQuery } from '@tanstack/react-query'
import { useEffect } from 'react'
import { z } from 'zod'
import { DetailPage } from '../../../patterns'
import { StateView } from '../../../patterns/StateView'
import { overviewApi } from '../../../features/data-package-detail/api'
import { packageNotes } from '../../../features/data-package-detail/notes'
import { asideSections, mainSections } from '../../../features/data-package-detail/sections'
import type { PackageOverview } from '../../../features/data-package-detail/types'

// The plan's own `validateSearch` sketch says `from?: 'simulate' | 'group'` —
// a typo in the plan, not in the server: app/api/data_packages.py's
// `get_data_package_overview` compares `from_` against `"simulate"` and
// `"access"` only, and app/services/package_overview.py's group-lens link is
// `?from=access&group=<id>` (`resolve_access_group_ctx`'s `back_href`). This
// mirrors the route the server actually serves, not the plan's prose.
const searchSchema = z.object({
  from: z.union([z.literal('simulate'), z.literal('access')]).optional(),
  user: z.string().optional(),
  group: z.string().optional(),
})

export const Route = createFileRoute('/admin/data-packages/$package_id')({
  validateSearch: searchSchema,
  component: DataPackageDetailRoute,
})

// One package, end to end — the React twin of admin_package_detail.html (not
// yet served; web/spa-routes.json keeps this route `spa: false` until Task 8
// flips it). Composition mirrors the DetailPage archetype: a header, the four
// `.apg-strip` notes ported to `Note`, a main column (Tables, Sharing) and an
// aside column (At a glance, Appears as).
function DataPackageDetailRoute() {
  const { package_id } = Route.useParams()
  const search = Route.useSearch()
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
        // "\u2190 " (the legacy `.apg-back` link's aria-hidden arrow) is part of
        // the visible label here — PageHeader's `back.label` is a plain
        // string, so the decorative/text split the legacy markup drew with a
        // separate `aria-hidden` span is not reproduced; the visible text
        // still matches exactly.
        back: overview.preview
          ? {
              href: overview.preview.back_href,
              label: `\u2190 Back to preview: ${overview.preview.name}`,
            }
          : overview.group
            ? { href: overview.group.back_href, label: `\u2190 Back to ${overview.group.name}` }
            : { href: '/admin/data-packages', label: '\u2190 Packages' },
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

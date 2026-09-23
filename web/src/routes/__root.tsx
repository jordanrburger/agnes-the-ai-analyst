import { createRootRouteWithContext, Outlet, useLocation } from '@tanstack/react-router'
import { useEffect } from 'react'
import type { RouterContext } from '../router'

export const Route = createRootRouteWithContext<RouterContext>()({
  component: () => <Outlet />,
  notFoundComponent: LegacyHandoff,
})

// A path the bundle has no screen for. If the server does NOT list it as a SPA
// route we are on a client-side transition into Jinja territory: hand the
// browser over with a full navigation (the server renders it). If the server
// DOES list it, the route list and the file routes disagree — say so; never
// reload, that would loop.
function LegacyHandoff() {
  const { bootstrap } = Route.useRouteContext()
  const { pathname } = useLocation()
  const isServerSpaRoute = bootstrap.routes.some((r) => r.spa && r.path === pathname)
  useEffect(() => {
    if (!isServerSpaRoute) window.location.assign(pathname + window.location.search)
  }, [isServerSpaRoute, pathname])
  if (!isServerSpaRoute) return null
  return (
    <p className="spa-missing" role="alert">
      This page is listed as an application route but the bundle has no screen for it. Add a file
      route under web/src/routes/ (web/spa-routes.json and the file routes must match).
    </p>
  )
}

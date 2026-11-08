import { createRootRouteWithContext, Outlet, useLocation } from '@tanstack/react-router'
import { useEffect } from 'react'
import type { RouterContext } from '../router'
import { RailPortal } from '../chrome/RailPortal'
import { ShellLayout } from '../chrome/ShellLayout'
import { ErrorPage } from '../features/error-page/ErrorPage'
import { FORBIDDEN } from '../features/error-page/forbidden'
import { NOT_FOUND } from '../features/error-page/notFound'
import { FeatureOff } from '../patterns/FeatureOff'
import type { Bootstrap, PageError } from '../bootstrap'
import { pageBootstrap } from '../pageData'
import { clientGate, createGateMemory, OPEN, type Gate } from '../routeGate'
import {
  clientNavigation,
  matchesTemplate,
  servedAsSpa,
  shellKey,
  shellSection,
} from '../routePattern'

export const Route = createRootRouteWithContext<RouterContext>()({
  beforeLoad: async ({ context, location }): Promise<{ gate: Gate; bootstrap: Bootstrap }> => {
    const memory = (context.gateMemory ??= createGateMemory())
    const gate = context.embedded
      ? OPEN
      : await clientGate(
          context.bootstrap,
          context.api,
          memory,
          location.pathname,
          location.searchStr,
        )
    if (gate.state === 'leave') {
      handoff.go(gate.href)
      return { gate, bootstrap: context.bootstrap }
    }
    const bootstrap = await pageBootstrap(
      context.bootstrap,
      context.api,
      memory.pageData,
      location.pathname,
      location.searchStr,
    )
    return { gate, bootstrap }
  },
  component: ServerGate,
  notFoundComponent: LegacyHandoff,
})

// Separated so a test can watch the handoff: jsdom's window.location is
// unforgeable, so there is no way to spy on the navigation itself.
export const handoff = { go: (url: string) => window.location.assign(url) }

// The server's route list is the switch, and it is the ONLY switch. A file
// route exists as soon as its screen is written — that is how a pilot is built
// and parity-tested before it is flipped on — so a client-side link could
// otherwise render a screen the server still serves from Jinja, and the reader
// would see the new page at a URL a reload takes straight back to the old one.
// Anything the list does not mark `spa: true` goes to the server.
function ServerGate() {
  const { bootstrap, embedded } = Route.useRouteContext()
  const { pathname } = useLocation()
  const navigation = clientNavigation(bootstrap)
  const page =
    navigation && !embedded ? (
      <ShellLayout bootstrap={bootstrap} pathname={pathname}>
        <GatedPage />
      </ShellLayout>
    ) : (
      <GatedPage />
    )
  if (!bootstrap.nav || embedded) return page
  return (
    <>
      <RailPortal nav={bootstrap.nav} />
      {page}
    </>
  )
}

function GatedPage() {
  const { bootstrap, embedded, gate } = Route.useRouteContext()
  const { pathname } = useLocation()
  if (bootstrap.error && pathname === bootstrap.route) return <ErrorState error={bootstrap.error} />
  if (gate.state === 'forbidden' && !servedAsSpa(bootstrap.routes, pathname))
    return <GateState gate={gate} />
  const off = bootstrap.feature_off
  const offHere = off && matchesTemplate(bootstrap.route, pathname)
  if (!offHere && !servedAsSpa(bootstrap.routes, pathname)) return <LegacyHandoff />
  const navigation = clientNavigation(bootstrap)
  if (
    !embedded &&
    shellKey(bootstrap.routes, pathname, navigation) !==
      shellKey(bootstrap.routes, bootstrap.route, navigation)
  )
    return <SectionHandoff />
  if (off && offHere)
    return (
      <FeatureOff
        name={off.name}
        what={off.what}
        settingHref={off.setting_href}
        askHref={bootstrap.instance.support?.find((part) => part.href)?.href}
      />
    )
  return <GateState gate={gate} />
}

function GateState({ gate }: { gate: Gate }) {
  const { bootstrap } = Route.useRouteContext()
  if (gate.state === 'leave') return null
  if (gate.state === 'off')
    return (
      <FeatureOff
        name={gate.off.name}
        what={gate.off.what}
        settingHref={gate.off.setting_href}
        askHref={bootstrap.instance.support?.find((part) => part.href)?.href}
      />
    )
  if (gate.state === 'not_found') return <PageNotFound />
  if (gate.state === 'forbidden') return <ErrorState error={gate.error ?? FORBIDDEN} />
  return <Outlet />
}

export { shellSection }

function SectionHandoff() {
  const { pathname } = useLocation()
  useEffect(() => {
    handoff.go(legacyHandoffUrl(pathname, window.location.search, window.location.hash))
  }, [pathname])
  return null
}

// The URL to hand the server: the whole address bar, not just the path. A
// deep link into a legacy page carries its query AND its fragment (a `#section`
// anchor, or a page whose own JS reads the hash for state) — dropping either
// lands the reader at the top of the right page instead of at the thing they
// clicked.
export function legacyHandoffUrl(pathname: string, search: string, hash: string): string {
  return pathname + search + hash
}

// A path the bundle has no screen for. If the server does NOT list it as a SPA
// route we are on a client-side transition into Jinja territory: hand the
// browser over with a full navigation (the server renders it). If the server
// DOES list it, the route list and the file routes disagree — say so; never
// reload, that would loop.
function LegacyHandoff() {
  const { bootstrap } = Route.useRouteContext()
  const { pathname } = useLocation()
  const shellAnswered = pathname === bootstrap.route && (bootstrap.error ?? bootstrap.feature_off)
  const isServerSpaRoute = servedAsSpa(bootstrap.routes, pathname) || Boolean(shellAnswered)
  const notFound = bootstrap.not_found === true && pathname === bootstrap.route
  useEffect(() => {
    if (!isServerSpaRoute && !notFound) {
      handoff.go(legacyHandoffUrl(pathname, window.location.search, window.location.hash))
    }
  }, [isServerSpaRoute, notFound, pathname])
  if (notFound) return <PageNotFound />
  if (!isServerSpaRoute) return null
  if (shellAnswered) return <GatedPage />
  return (
    <p className="spa-missing" role="alert">
      This page is listed as an application route but the bundle has no screen for it. Add a file
      route under web/src/routes/ (web/spa-routes.json and the file routes must match).
    </p>
  )
}

function PageNotFound() {
  return <ErrorState error={NOT_FOUND} />
}

function ErrorState({ error }: { error: PageError }) {
  const { bootstrap } = Route.useRouteContext()
  const instance = bootstrap.instance.name
  useEffect(() => {
    const before = document.title
    const title = `Error ${error.code} — ${instance}`
    document.title = title
    return () => {
      if (document.title === title) document.title = before
    }
  }, [error.code, instance])
  return <ErrorPage error={error} />
}

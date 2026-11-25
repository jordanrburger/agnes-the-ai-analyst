import {
  createRootRouteWithContext,
  Outlet,
  useLocation,
  useRouterState,
} from '@tanstack/react-router'
import { useEffect } from 'react'
import type { RouterContext } from '../router'
import { RailPortal } from '../chrome/RailPortal'
import { useAskAnywhere } from '../chrome/askAnywhere/useAskAnywhere'
import { ShellLayout } from '../chrome/ShellLayout'
import { ErrorPage } from '../features/error-page/ErrorPage'
import { FORBIDDEN } from '../features/error-page/forbidden'
import { NOT_FOUND } from '../features/error-page/notFound'
import { FeatureOff } from '../patterns/FeatureOff'
import { settleFrame } from '../afterFrame'
import { leaveEarlyFrame } from '../artifactOpen'
import type { Bootstrap, PageError } from '../bootstrap'
import { useTellPaneUnavailable } from '../embeddedUnavailable'
import { pageBootstrap } from '../pageData'
import { clientGate, createGateMemory, OPEN, type Gate } from '../routeGate'
import { isServerPath, servedAsSpa, shellKey } from '../routePattern'

export const Route = createRootRouteWithContext<RouterContext>()({
  beforeLoad: async ({ context, location }): Promise<{ gate: Gate; bootstrap: Bootstrap }> => {
    const memory = (context.gateMemory ??= createGateMemory())
    leaveEarlyFrame(location.pathname)
    const early =
      memory.firstLoad && !context.embedded
        ? pageBootstrap(
            context.bootstrap,
            context.api,
            memory.pageData,
            location.pathname,
            location.searchStr,
          )
        : null
    early?.catch(() => undefined)
    const gate = context.embedded
      ? OPEN
      : await clientGate(
          context.bootstrap,
          context.api,
          memory,
          location.pathname,
          location.searchStr,
        )
    if (gate.state !== 'open') {
      leaveEarlyFrame(null)
      settleFrame()
    }
    if (gate.state === 'leave') {
      handoff.go(gate.href)
      return { gate, bootstrap: context.bootstrap }
    }
    const bootstrap = await (early && gate.state === 'open'
      ? early
      : pageBootstrap(
          context.bootstrap,
          context.api,
          memory.pageData,
          location.pathname,
          location.searchStr,
        ))
    return { gate, bootstrap }
  },
  component: ServerGate,
  notFoundComponent: LegacyHandoff,
})

const renderedPath = (pathname: string) =>
  pathname.length > 1 ? pathname.replace(/\/$/, '') : pathname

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
  const pathname = useRouterState({
    select: (state) => renderedPath(state.matches.at(-1)?.pathname ?? state.location.pathname),
  })
  useAskAnywhere(bootstrap.user.can_chat === true && !embedded)
  const page = !embedded ? (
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
  if (bootstrap.error && isServerPath(pathname, bootstrap.route))
    return <ErrorState error={bootstrap.error} />
  if (!servedAsSpa(bootstrap.routes, pathname)) return <LegacyHandoff />
  if (
    !embedded &&
    shellKey(bootstrap.routes, pathname) !== shellKey(bootstrap.routes, bootstrap.route)
  )
    return <SectionHandoff />
  return <GateState gate={gate} />
}

function GateState({ gate }: { gate: Gate }) {
  const { bootstrap } = Route.useRouteContext()
  useTellPaneUnavailable(gate.state === 'not_found' || gate.state === 'forbidden', bootstrap.framed)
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
  if (gate.state === 'not_found') return <ErrorState error={gate.error ?? NOT_FOUND} />
  if (gate.state === 'forbidden') return <ErrorState error={gate.error ?? FORBIDDEN} />
  return <Outlet />
}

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
  const answeredHere = isServerPath(pathname, bootstrap.route)
  const shellAnswered = answeredHere && bootstrap.error
  const isServerSpaRoute = servedAsSpa(bootstrap.routes, pathname) || Boolean(shellAnswered)
  const notFound = bootstrap.not_found === true && answeredHere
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
  const { bootstrap, api } = Route.useRouteContext()
  const instance = bootstrap.instance.name
  useEffect(() => {
    const before = document.title
    const title = `Error ${error.code} — ${instance}`
    document.title = title
    return () => {
      if (document.title === title) document.title = before
    }
  }, [error.code, instance])
  return <ErrorPage error={error} api={api} />
}

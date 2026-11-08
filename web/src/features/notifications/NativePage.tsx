import {
  createMemoryHistory,
  createRouter,
  ErrorComponent,
  RouterProvider,
  useRouteContext,
  useRouter,
} from '@tanstack/react-router'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { routeLinkClick } from '../../clientLinks'
import { ApiError } from '../../api/errors'

import { PaneSkeleton } from './skeletons'
import { sessionFetch } from '../../api/sessionExpiry'

export const UNAVAILABLE_TEXT =
  'You can’t open this page any more. You may have lost access, or it was deleted.'

function isUnavailable(error: unknown): boolean {
  return error instanceof ApiError && (error.status === 403 || error.status === 404)
}

function Unavailable({ report }: { report: (unavailable: boolean) => void }) {
  useEffect(() => {
    report(true)
    return () => report(false)
  }, [report])
  return (
    <p className="tw:m-0 tw:text-sm tw:text-muted-foreground" data-pane-unavailable>
      {UNAVAILABLE_TEXT}
    </p>
  )
}

type Access = 'pending' | 'ok' | 'denied'

const OPENABLE = new Set<string>()

function blocksAccess(response: Response): boolean {
  if (response.status === 401 || response.status === 403 || response.status === 404) return true
  if (!response.redirected) return false
  try {
    return new URL(response.url, window.location.origin).pathname.startsWith('/login')
  } catch {
    return false
  }
}

function usePreflight(href: string): Access {
  const [result, setResult] = useState<{ href: string; access: Access } | null>(null)
  useEffect(() => {
    if (OPENABLE.has(href)) return
    const controller = new AbortController()
    sessionFetch(href, {
      headers: { Accept: 'text/html' },
      credentials: 'same-origin',
      signal: controller.signal,
    })
      .then((response) => {
        if (blocksAccess(response)) {
          setResult({ href, access: 'denied' })
          return
        }
        OPENABLE.add(href)
        setResult({ href, access: 'ok' })
      })
      .catch(() => {
        if (!controller.signal.aborted) setResult({ href, access: 'ok' })
      })
    return () => controller.abort()
  }, [href])
  if (OPENABLE.has(href)) return 'ok'
  return result?.href === href ? result.access : 'pending'
}

export function resetNativePreflight() {
  OPENABLE.clear()
}

export interface NativePageProps {
  href: string
  stylesheets: string[]
  onLocation: (href: string) => void
  onLeave: (href: string) => void
  onUnavailable?: (unavailable: boolean) => void
}

function useStylesheets(hrefs: string[]) {
  const key = hrefs.join('\n')
  useEffect(() => {
    const loaded = new Set(
      Array.from(document.querySelectorAll<HTMLLinkElement>('link[rel="stylesheet"]'), (link) =>
        link.getAttribute('href'),
      ),
    )
    const added = (key ? key.split('\n') : [])
      .filter((sheet) => !loaded.has(sheet))
      .map((sheet) => {
        const link = document.createElement('link')
        link.rel = 'stylesheet'
        link.href = sheet
        link.dataset.inboxPane = ''
        document.head.appendChild(link)
        return link
      })
    return () => added.forEach((link) => link.remove())
  }, [key])
}

function useKeepTitle() {
  useEffect(() => {
    const title = document.title
    return () => {
      document.title = title
    }
  }, [])
}

export function NativePage({
  href,
  stylesheets,
  onLocation,
  onLeave,
  onUnavailable,
}: NativePageProps) {
  useStylesheets(stylesheets)
  useKeepTitle()
  const main = useRouter()
  const { bootstrap } = useRouteContext({ from: '__root__' })
  const unavailableRef = useRef(onUnavailable)
  useEffect(() => {
    unavailableRef.current = onUnavailable
  })
  const report = useCallback((unavailable: boolean) => unavailableRef.current?.(unavailable), [])
  const access = usePreflight(href)
  const pane = useMemo(() => {
    return createRouter({
      routeTree: main.routeTree,
      parseSearch: main.options.parseSearch,
      stringifySearch: main.options.stringifySearch,
      context: { ...main.options.context, embedded: true },
      defaultPreload: false,
      defaultPendingComponent: PaneSkeleton,
      defaultPendingMs: 0,
      defaultPendingMinMs: 150,
      defaultErrorComponent: ({ error }) =>
        isUnavailable(error) ? <Unavailable report={report} /> : <ErrorComponent error={error} />,
      history: createMemoryHistory({ initialEntries: [href] }),
    })
  }, [main, href, report])
  useEffect(() => {
    const start = pane.history.location.pathname
    return pane.history.subscribe(({ location }) => {
      const next = location.pathname + location.search + location.hash
      if (location.pathname === start) onLocation(next)
      else onLeave(next)
    })
  }, [pane, onLocation, onLeave])
  if (access === 'pending') return <PaneSkeleton />
  if (access === 'denied') return <Unavailable report={report} />
  return (
    <div
      className="tw:contents"
      onClick={(event) => {
        if (bootstrap.client_navigation)
          routeLinkClick(event.nativeEvent, bootstrap, pane.history, true)
      }}
    >
      <RouterProvider key={href} router={pane} />
    </div>
  )
}

import {
  createMemoryHistory,
  createRouter,
  ErrorComponent,
  RouterProvider,
  useRouter,
} from '@tanstack/react-router'
import { useEffect, useMemo, useRef } from 'react'
import { ApiError } from '../../api/errors'

import { PaneSkeleton } from './skeletons'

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
  const unavailableRef = useRef(onUnavailable)
  useEffect(() => {
    unavailableRef.current = onUnavailable
  })
  const pane = useMemo(() => {
    const report = (unavailable: boolean) => unavailableRef.current?.(unavailable)
    return createRouter({
      routeTree: main.routeTree,
      context: main.options.context,
      defaultPreload: false,
      defaultPendingComponent: PaneSkeleton,
      defaultPendingMs: 0,
      defaultPendingMinMs: 150,
      defaultNotFoundComponent: () => <Unavailable report={report} />,
      defaultErrorComponent: ({ error }) =>
        isUnavailable(error) ? <Unavailable report={report} /> : <ErrorComponent error={error} />,
      history: createMemoryHistory({ initialEntries: [href] }),
    })
  }, [main, href])
  useEffect(() => {
    const start = pane.history.location.pathname
    return pane.history.subscribe(({ location }) => {
      const next = location.pathname + location.search + location.hash
      if (location.pathname === start) onLocation(next)
      else onLeave(next)
    })
  }, [pane, onLocation, onLeave])
  return <RouterProvider key={href} router={pane} />
}

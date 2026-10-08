import {
  createMemoryHistory,
  createRouter,
  RouterProvider,
  useRouter,
} from '@tanstack/react-router'
import { useEffect, useMemo } from 'react'

import { PaneSkeleton } from './skeletons'

export interface NativePageProps {
  href: string
  stylesheets: string[]
  onLocation: (href: string) => void
  onLeave: (href: string) => void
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

export function NativePage({ href, stylesheets, onLocation, onLeave }: NativePageProps) {
  useStylesheets(stylesheets)
  useKeepTitle()
  const main = useRouter()
  const pane = useMemo(
    () =>
      createRouter({
        routeTree: main.routeTree,
        context: main.options.context,
        defaultPreload: false,
        defaultPendingComponent: PaneSkeleton,
        defaultPendingMs: 0,
        defaultPendingMinMs: 150,
        history: createMemoryHistory({ initialEntries: [href] }),
      }),
    [main, href],
  )
  useEffect(() => {
    const start = pane.history.location.pathname
    return pane.history.subscribe(({ location }) => {
      const next = location.pathname + location.search + location.hash
      if (location.pathname === start) onLocation(next)
      else onLeave(next)
    })
  }, [pane, onLocation, onLeave])
  return <RouterProvider router={pane} />
}

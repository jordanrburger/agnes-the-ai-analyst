import {
  createMemoryHistory,
  createRouter,
  RouterProvider,
  useRouter,
} from '@tanstack/react-router'
import { useEffect, useMemo } from 'react'

export interface NativePageProps {
  href: string
  onLocation: (href: string) => void
  onLeave: (href: string) => void
}

export function NativePage({ href, onLocation, onLeave }: NativePageProps) {
  const main = useRouter()
  const pane = useMemo(
    () =>
      createRouter({
        routeTree: main.routeTree,
        context: main.options.context,
        defaultPreload: false,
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

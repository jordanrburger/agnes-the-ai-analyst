import {
  RouterContextProvider,
  createMemoryHistory,
  createRootRoute,
  createRouter,
} from '@tanstack/react-router'
import { useState, type ReactNode } from 'react'

export function InRouter({ children, at = '/' }: { children: ReactNode; at?: string }) {
  const [router] = useState(() =>
    createRouter({
      routeTree: createRootRoute(),
      history: createMemoryHistory({ initialEntries: [at] }),
    }),
  )
  return <RouterContextProvider router={router}>{children}</RouterContextProvider>
}

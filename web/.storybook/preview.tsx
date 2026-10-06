import type { Decorator, Preview } from '@storybook/react-vite'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import {
  createMemoryHistory,
  createRootRoute,
  createRouter,
  RouterContextProvider,
} from '@tanstack/react-router'
import { useEffect, useState } from 'react'
import './legacy-styles'
import '../src/styles.css'
import '../src/patterns/patterns.css'

const THEMES = ['paper', 'blue', 'navy', 'dark'] as const

const WithShell: Decorator = (Story, context) => {
  const theme = String(context.globals.theme ?? 'paper')
  useEffect(() => {
    document.documentElement.dataset.theme = theme
    document.documentElement.dataset.uiLayout = 'rail'
  }, [theme])
  const [queryClient] = useState(
    () => new QueryClient({ defaultOptions: { queries: { retry: false } } }),
  )
  const [router] = useState(() =>
    createRouter({
      routeTree: createRootRoute(),
      history: createMemoryHistory({ initialEntries: ['/'] }),
    }),
  )
  return (
    <QueryClientProvider client={queryClient}>
      <div className="container">
        <main id="main-content">
          <div id="agnes-spa">
            <RouterContextProvider router={router}>
              <Story />
            </RouterContextProvider>
          </div>
        </main>
      </div>
      <div data-agnes-spa-portal className="tailwindcss-preflight" />
    </QueryClientProvider>
  )
}

const preview: Preview = {
  decorators: [WithShell],
  globalTypes: {
    theme: {
      description: 'Agnes theme',
      toolbar: {
        title: 'Theme',
        icon: 'paintbrush',
        items: THEMES.map((value) => ({ value, title: value })),
        dynamicTitle: true,
      },
    },
  },
  initialGlobals: { theme: 'paper' },
  parameters: {
    layout: 'fullscreen',
    controls: { expanded: true },
    a11y: { test: 'todo' },
  },
  tags: ['autodocs'],
}

export default preview

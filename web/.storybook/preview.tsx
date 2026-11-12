import { TooltipProvider } from '@keboola/design'
import type { Decorator, Preview } from '@storybook/react-vite'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import {
  createMemoryHistory,
  createRootRoute,
  createRouter,
  RouterContextProvider,
} from '@tanstack/react-router'
import { useLayoutEffect, useState } from 'react'
import blueBrand from '../../app/brand_assets/agnes-blue.json'
import navyBrand from '../../app/brand_assets/agnes-navy.json'
import paperBrand from '../../app/brand_assets/agnes-paper.json'
import { spaThemeTokensCss, type SpaTheme } from '../src/theme/spa-theme-tokens'
import './legacy-styles'
import '../src/styles.css'
import '../src/patterns/patterns.css'

const THEMES = ['paper', 'blue', 'navy', 'dark'] as const

const SPA_THEMES: Record<(typeof THEMES)[number], SpaTheme> = {
  paper: paperBrand.theme,
  blue: blueBrand.theme,
  navy: navyBrand.theme,
  dark: { ...blueBrand.theme, colorsDark: navyBrand.theme.colorsDark },
}

function applySpaTokens(theme: (typeof THEMES)[number]): void {
  let style = document.getElementById('agnes-spa-tokens')
  if (!style) {
    style = document.createElement('style')
    style.id = 'agnes-spa-tokens'
    document.head.append(style)
  }
  style.textContent = spaThemeTokensCss(SPA_THEMES[theme])
}

const WithShell: Decorator = (Story, context) => {
  const requested = String(context.globals.theme ?? 'paper')
  const theme = THEMES.find((t) => t === requested) ?? 'paper'
  useLayoutEffect(() => {
    applySpaTokens(theme)
    document.documentElement.dataset.theme = theme
    document.documentElement.dataset.uiLayout = 'rail'
  }, [theme])
  const sheet = context.parameters.sheet === true
  useLayoutEffect(() => {
    document.body.classList.toggle('page-sheet', sheet)
  }, [sheet])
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
      <div
        className={
          context.parameters.chrome === 'admin' ? 'container container--full' : 'container'
        }
      >
        <main id="main-content">
          <div id="agnes-spa">
            <RouterContextProvider router={router}>
              <TooltipProvider>
                <Story />
              </TooltipProvider>
            </RouterContextProvider>
          </div>
        </main>
      </div>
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

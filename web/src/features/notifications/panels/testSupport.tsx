import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import {
  createMemoryHistory,
  createRootRoute,
  createRouter,
  RouterProvider,
} from '@tanstack/react-router'
import { createContext, useContext, useState, type ReactNode } from 'react'
import { vi } from 'vitest'
import { createApiClient, type ApiClient } from '../../../api/client'
import type { NotificationItem } from '../api'
import { InboxTestProviders } from '../testProviders'

export type Handler = (request: Request) => Response | Promise<Response>

export interface Call {
  method: string
  path: string
  body: unknown
}

export function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

export function stubApi(handlers: Record<string, Handler>) {
  const calls: Call[] = []
  vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
    const request = new Request(input, init)
    const text = await request.clone().text()
    const path = new URL(request.url).pathname
    calls.push({ method: request.method, path, body: text ? JSON.parse(text) : null })
    const handler = handlers[`${request.method} ${path}`]
    return handler ? handler(request) : json({ detail: 'unhandled' }, 500)
  })
  stubbed = createApiClient('csrf-test', 'http://localhost')
  return calls
}

let stubbed: ApiClient | null = null

export function currentApi(): ApiClient {
  if (!stubbed) throw new Error('call stubApi first')
  return stubbed
}

export function Providers({ children }: { children: ReactNode }) {
  const [client] = useState(
    () => new QueryClient({ defaultOptions: { queries: { retry: false } } }),
  )
  return (
    <QueryClientProvider client={client}>
      <InboxTestProviders>{children}</InboxTestProviders>
    </QueryClientProvider>
  )
}

export function RoutedProviders({ children }: { children: ReactNode }) {
  const [router] = useState(() =>
    createRouter({
      routeTree: createRootRoute({ component: RoutedContent }),
      history: createMemoryHistory({ initialEntries: ['/'] }),
    }),
  )
  return (
    <Providers>
      <Content.Provider value={children}>
        <RouterProvider router={router} />
      </Content.Provider>
    </Providers>
  )
}

const Content = createContext<ReactNode>(null)

function RoutedContent() {
  return useContext(Content)
}

export const NOW = new Date('2026-10-08T12:00:00Z')

export function notification(overrides: Partial<NotificationItem> = {}): NotificationItem {
  return {
    id: 'n1',
    kind: 'artifact_mention',
    title: 'Q3 revenue plan',
    body: 'Mentioned you · Marek Svoboda',
    url: 'https://reader.example.com/p/sh_9f2/review#rv-thread-th_41',
    reason: 'You were mentioned',
    target_type: 'artifact',
    target_id: 'art_7',
    created_at: '2026-10-08T09:00:00Z',
    read_at: null,
    resolved_at: null,
    resolution: null,
    needs_you: false,
    frame_url: null,
    ...overrides,
  } as NotificationItem
}

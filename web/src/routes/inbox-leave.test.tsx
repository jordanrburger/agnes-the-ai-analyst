import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../api/client'
import type { Bootstrap } from '../bootstrap'
import { createAppRouter } from '../router'
import { handoff } from './__root'

vi.mock('../features/notifications/InboxPage', () => ({
  InboxPage: ({ onLeave }: { onLeave: (href: string) => void }) => (
    <button type="button" onClick={() => onLeave('/admin/server-config/chat')}>
      Chat
    </button>
  ),
}))

afterEach(() => vi.restoreAllMocks())

describe('Inbox', () => {
  it('loads the page a pane link leads to in full, so its own frame and rail come with it', async () => {
    const go = vi.spyOn(handoff, 'go').mockImplementation(() => {})
    const bootstrap: Bootstrap = {
      user: { id: '1', email: 'ada@example.com', name: 'Ada', is_admin: true },
      csrf_token: 'csrf-test',
      instance: { name: 'Acme Analyst', brand: 'Agnes' },
      route: '/inbox',
      routes: [
        { path: '/inbox', spa: true },
        { path: '/admin/server-config/{area}', spa: true },
      ],
    }
    const router = createAppRouter(
      bootstrap,
      createApiClient('csrf-test', 'http://localhost'),
      createMemoryHistory({ initialEntries: ['/inbox'] }),
    )
    render(
      <QueryClientProvider client={new QueryClient()}>
        <RouterProvider router={router} />
      </QueryClientProvider>,
    )
    await userEvent.click(await screen.findByRole('button', { name: 'Chat' }))
    expect(go).toHaveBeenCalledWith('/admin/server-config/chat')
    expect(router.state.location.pathname).toBe('/inbox')
  })
})

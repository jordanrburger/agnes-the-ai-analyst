import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { createMemoryHistory, RouterProvider } from '@tanstack/react-router'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { Bootstrap } from '../../bootstrap'
import { createAppRouter } from '../../router'
import { SlackBindPage } from './SlackBindPage'

afterEach(() => vi.unstubAllGlobals())

describe('SlackBindPage', () => {
  it('redeems the code on confirm', async () => {
    const bind = vi.fn().mockResolvedValue('ok')
    render(<SlackBindPage brand="Agnes" email="a@example.com" code="123456" bind={bind} />)
    fireEvent.click(screen.getByRole('button'))
    await waitFor(() => expect(bind).toHaveBeenCalledWith('123456'))
  })

  it('never calls the API without a code', () => {
    const bind = vi.fn()
    render(<SlackBindPage brand="Agnes" email="a@example.com" code={null} bind={bind} />)
    expect(bind).not.toHaveBeenCalled()
  })

  it('redeems an all-digit code from the Slack link', async () => {
    const posted: unknown[] = []
    vi.stubGlobal('fetch', async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = new Request(input, init)
      posted.push(await req.json())
      return new Response('{}', { status: 200, headers: { 'Content-Type': 'application/json' } })
    })
    const path = '/slack/bind?code=908528'
    const bootstrap: Bootstrap = {
      user: { id: '1', email: 'ada@example.com', name: 'Ada', is_admin: false },
      csrf_token: 'tok',
      instance: { name: 'Agnes', brand: 'Agnes' },
      route: path,
      routes: [{ path: '/slack/bind', spa: true }],
    }
    const router = createAppRouter(
      bootstrap,
      createApiClient('tok', 'http://localhost'),
      createMemoryHistory({ initialEntries: [path] }),
    )
    render(
      <QueryClientProvider client={new QueryClient()}>
        <RouterProvider router={router} />
      </QueryClientProvider>,
    )
    const form = await waitFor(() => {
      const found = document.querySelector('form')
      expect(found).not.toBeNull()
      return found as HTMLFormElement
    })
    fireEvent.submit(form)
    await waitFor(() => expect(posted).toEqual([{ code: '908528' }]))
  })
})

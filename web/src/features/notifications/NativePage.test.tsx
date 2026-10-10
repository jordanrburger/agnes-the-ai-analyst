import {
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
  Outlet,
  RouterProvider,
} from '@tanstack/react-router'
import { render, screen, waitFor } from '@testing-library/react'
import { useState } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../api/errors'
import { NativePage, resetNativePreflight, UNAVAILABLE_TEXT } from './NativePage'

const preflight = vi.fn<(url: string) => Promise<Response>>()

function answer(status: number, extra: { redirected?: boolean; url?: string } = {}): Response {
  const response = new Response(status === 204 ? null : '<html></html>', { status })
  if (extra.redirected !== undefined)
    Object.defineProperty(response, 'redirected', { value: extra.redirected })
  if (extra.url !== undefined) Object.defineProperty(response, 'url', { value: extra.url })
  return response
}

beforeEach(() => {
  resetNativePreflight()
  preflight.mockReset()
  preflight.mockImplementation(async () => answer(200))
  vi.stubGlobal('fetch', (input: RequestInfo | URL) => preflight(String(input)))
})

afterEach(() => vi.unstubAllGlobals())

function failing(error: Error) {
  return {
    loader: () => {
      throw error
    },
    component: () => <p>Never shown</p>,
  }
}

function setup(onUnavailable: (value: boolean) => void) {
  let setHref: (href: string) => void = () => undefined
  function Host() {
    const [href, update] = useState('/ok')
    setHref = update
    return (
      <NativePage
        href={href}
        stylesheets={[]}
        onLocation={() => undefined}
        onLeave={() => undefined}
        onUnavailable={onUnavailable}
      />
    )
  }
  const root = createRootRoute({ component: Outlet })
  const routeTree = root.addChildren([
    createRoute({ getParentRoute: () => root, path: '/host', component: Host }),
    createRoute({ getParentRoute: () => root, path: '/ok', component: () => <p>Fine</p> }),
    createRoute({
      getParentRoute: () => root,
      path: '/forbidden',
      ...failing(new ApiError('Wallet grant required', 403)),
    }),
    createRoute({
      getParentRoute: () => root,
      path: '/missing',
      ...failing(new ApiError('Not found', 404)),
    }),
    createRoute({
      getParentRoute: () => root,
      path: '/broken',
      ...failing(new Error('Something else broke')),
    }),
  ])
  const router = createRouter({
    routeTree,
    history: createMemoryHistory({ initialEntries: ['/host'] }),
  })
  render(<RouterProvider router={router} />)
  return { go: (href: string) => setHref(href) }
}

describe('NativePage route failures', () => {
  it.each([
    ['403', '/forbidden'],
    ['404', '/missing'],
  ])('shows the friendly message when the page’s route fails with a %s', async (_status, path) => {
    const onUnavailable = vi.fn()
    const { go } = setup(onUnavailable)
    await screen.findByText('Fine')
    go(path)
    expect(await screen.findByText(UNAVAILABLE_TEXT)).toBeInTheDocument()
    await waitFor(() => expect(onUnavailable).toHaveBeenLastCalledWith(true))
  })

  it('leaves any other route failure to the generic error', async () => {
    const onUnavailable = vi.fn()
    const { go } = setup(onUnavailable)
    await screen.findByText('Fine')
    go('/broken')
    expect(await screen.findByText('Something else broke')).toBeInTheDocument()
    expect(screen.queryByText(UNAVAILABLE_TEXT)).toBeNull()
    expect(onUnavailable).not.toHaveBeenCalledWith(true)
  })

  it('clears when the pane moves to a page that works', async () => {
    const onUnavailable = vi.fn()
    const { go } = setup(onUnavailable)
    await screen.findByText('Fine')
    go('/forbidden')
    await screen.findByText(UNAVAILABLE_TEXT)
    go('/ok')
    await screen.findByText('Fine')
    await waitFor(() => expect(onUnavailable).toHaveBeenLastCalledWith(false))
    expect(screen.queryByText(UNAVAILABLE_TEXT)).toBeNull()
  })
})

describe('NativePage preflight', () => {
  const mounted = vi.fn()

  function mountSetup() {
    mounted.mockClear()
    const onUnavailable = vi.fn()
    function Page() {
      mounted()
      return <p>Page mounted</p>
    }
    const root = createRootRoute({ component: Outlet })
    const routeTree = root.addChildren([
      createRoute({
        getParentRoute: () => root,
        path: '/host',
        component: () => (
          <NativePage
            href="/wallet"
            stylesheets={[]}
            onLocation={() => undefined}
            onLeave={() => undefined}
            onUnavailable={onUnavailable}
          />
        ),
      }),
      createRoute({ getParentRoute: () => root, path: '/wallet', component: Page }),
    ])
    const router = createRouter({
      routeTree,
      history: createMemoryHistory({ initialEntries: ['/host'] }),
    })
    const view = render(<RouterProvider router={router} />)
    return { onUnavailable, view }
  }

  it('shows the unavailable text for a 403 and never mounts the page', async () => {
    preflight.mockImplementation(async () => answer(403))
    const { onUnavailable } = mountSetup()
    expect(await screen.findByText(UNAVAILABLE_TEXT)).toBeInTheDocument()
    await waitFor(() => expect(onUnavailable).toHaveBeenLastCalledWith(true))
    expect(mounted).not.toHaveBeenCalled()
    expect(preflight).toHaveBeenCalledWith('/wallet')
  })

  it.each([404, 401])('treats a %s the same way', async (status) => {
    preflight.mockImplementation(async () => answer(status))
    mountSetup()
    expect(await screen.findByText(UNAVAILABLE_TEXT)).toBeInTheDocument()
    expect(mounted).not.toHaveBeenCalled()
  })

  it('treats a redirect to the login page as unavailable', async () => {
    preflight.mockImplementation(async () =>
      answer(200, { redirected: true, url: 'http://localhost/login?next=%2Fwallet' }),
    )
    mountSetup()
    expect(await screen.findByText(UNAVAILABLE_TEXT)).toBeInTheDocument()
    expect(mounted).not.toHaveBeenCalled()
  })

  it('shows the skeleton while the preflight is in flight, then mounts the page on a 200', async () => {
    let release: (response: Response) => void = () => undefined
    preflight.mockImplementation(() => new Promise<Response>((resolve) => (release = resolve)))
    mountSetup()
    await waitFor(() => expect(document.querySelector('[data-pane-skeleton]')).not.toBeNull())
    expect(mounted).not.toHaveBeenCalled()
    release(answer(200))
    expect(await screen.findByText('Page mounted')).toBeInTheDocument()
    expect(document.querySelector('[data-pane-skeleton]')).toBeNull()
  })

  it('mounts the page when the preflight itself fails, and asks again next time', async () => {
    preflight.mockImplementationOnce(async () => {
      throw new TypeError('offline')
    })
    const first = mountSetup()
    expect(await screen.findByText('Page mounted')).toBeInTheDocument()
    first.view.unmount()
    mountSetup()
    await screen.findByText('Page mounted')
    expect(preflight).toHaveBeenCalledTimes(2)
  })

  it('remembers a page that opened, so reopening it does not ask again', async () => {
    const first = mountSetup()
    await screen.findByText('Page mounted')
    first.view.unmount()
    mountSetup()
    await screen.findByText('Page mounted')
    expect(preflight).toHaveBeenCalledTimes(1)
  })

  it('asks again after a refusal instead of remembering it', async () => {
    preflight.mockImplementationOnce(async () => answer(403))
    const first = mountSetup()
    await screen.findByText(UNAVAILABLE_TEXT)
    first.view.unmount()
    mountSetup()
    await screen.findByText('Page mounted')
    expect(preflight).toHaveBeenCalledTimes(2)
  })
})

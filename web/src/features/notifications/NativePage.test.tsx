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
import { describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../api/errors'
import { NativePage, UNAVAILABLE_TEXT } from './NativePage'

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
    expect(onUnavailable).toHaveBeenLastCalledWith(true)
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

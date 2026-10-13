import {
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
  RouterProvider,
} from '@tanstack/react-router'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { afterEach, describe, expect, it } from 'vitest'
import { UrlTabs, type UrlTabsSource } from './UrlTabs'

const TABS = [
  { id: 'cursor', title: 'Cursor', content: <p>Cursor guide</p> },
  { id: 'vscode', title: 'VS Code', content: <p>VS Code guide</p> },
  { id: 'codex', title: 'Codex', content: <p>Codex guide</p> },
]

function buildRouter(initialPath: string, source: UrlTabsSource, rememberKey?: string) {
  const rootRoute = createRootRoute()
  const pageRoute = createRoute({
    getParentRoute: () => rootRoute,
    path: '/guide',
    component: () => (
      <UrlTabs
        label="Tool"
        tabs={TABS}
        source={source}
        defaultTab="vscode"
        rememberKey={rememberKey}
      />
    ),
  })
  return createRouter({
    routeTree: rootRoute.addChildren([pageRoute]),
    history: createMemoryHistory({ initialEntries: [initialPath] }),
  })
}

function selected(): string | null {
  return screen.getByRole('tab', { selected: true }).textContent
}

afterEach(() => window.localStorage.clear())

describe('UrlTabs — query param', () => {
  it('opens the tab a deep link names', async () => {
    render(<RouterProvider router={buildRouter('/guide?tool=codex', { param: 'tool' })} />)
    expect(await screen.findByText('Codex guide')).toBeInTheDocument()
    expect(selected()).toBe('Codex')
  })

  it('falls back to the default tab for a missing or unknown value', async () => {
    render(<RouterProvider router={buildRouter('/guide?tool=nope', { param: 'tool' })} />)
    expect(await screen.findByText('VS Code guide')).toBeInTheDocument()
  })

  it('writes the chosen tab to the URL and keeps the other params', async () => {
    const user = userEvent.setup()
    const router = buildRouter('/guide?view=full', { param: 'tool' })
    render(<RouterProvider router={router} />)
    await user.click(await screen.findByRole('tab', { name: 'Cursor' }))
    await waitFor(() =>
      expect(router.state.location.search).toEqual({ view: 'full', tool: 'cursor' }),
    )
    expect(screen.getByText('Cursor guide')).toBeInTheDocument()
  })

  it('switches tabs on back and forward', async () => {
    const user = userEvent.setup()
    const router = buildRouter('/guide', { param: 'tool' })
    render(<RouterProvider router={router} />)
    await user.click(await screen.findByRole('tab', { name: 'Cursor' }))
    await user.click(screen.getByRole('tab', { name: 'Codex' }))
    expect(await screen.findByText('Codex guide')).toBeInTheDocument()
    router.history.back()
    expect(await screen.findByText('Cursor guide')).toBeInTheDocument()
    router.history.back()
    expect(await screen.findByText('VS Code guide')).toBeInTheDocument()
    router.history.forward()
    expect(await screen.findByText('Cursor guide')).toBeInTheDocument()
  })

  it('opens the remembered tab when the URL names none', async () => {
    window.localStorage.setItem('test.tool', 'codex')
    render(<RouterProvider router={buildRouter('/guide', { param: 'tool' }, 'test.tool')} />)
    expect(await screen.findByText('Codex guide')).toBeInTheDocument()
  })

  it('remembers the tab the reader chose', async () => {
    const user = userEvent.setup()
    render(<RouterProvider router={buildRouter('/guide', { param: 'tool' }, 'test.tool')} />)
    await user.click(await screen.findByRole('tab', { name: 'Cursor' }))
    expect(window.localStorage.getItem('test.tool')).toBe('cursor')
  })
})

describe('UrlTabs — hash', () => {
  it('opens the tab the hash names', async () => {
    render(<RouterProvider router={buildRouter('/guide#codex', { hash: true })} />)
    expect(await screen.findByText('Codex guide')).toBeInTheDocument()
  })

  it('writes the chosen tab to the hash and switches back on back', async () => {
    const user = userEvent.setup()
    const router = buildRouter('/guide', { hash: true })
    render(<RouterProvider router={router} />)
    await user.click(await screen.findByRole('tab', { name: 'Cursor' }))
    await waitFor(() => expect(router.state.location.hash).toBe('cursor'))
    router.history.back()
    expect(await screen.findByText('VS Code guide')).toBeInTheDocument()
  })

  it('keeps the open tab when the hash points at something else on the page', async () => {
    const user = userEvent.setup()
    const router = buildRouter('/guide', { hash: true })
    render(<RouterProvider router={router} />)
    await user.click(await screen.findByRole('tab', { name: 'Codex' }))
    await router.navigate({ href: '/guide#privacy' })
    await waitFor(() => expect(router.state.location.hash).toBe('privacy'))
    expect(screen.getByText('Codex guide')).toBeInTheDocument()
  })
})

describe('UrlTabs — changing tabs', () => {
  it('falls back to a remaining tab when the open one is removed', async () => {
    function Shrinking() {
      const [tabs, setTabs] = useState(TABS)
      return (
        <>
          <UrlTabs label="Tool" tabs={tabs} source={{ hash: true }} defaultTab="vscode" />
          <p role="presentation" onClick={() => setTabs(TABS.filter((tab) => tab.id !== 'vscode'))}>
            drop vscode
          </p>
        </>
      )
    }
    const rootRoute = createRootRoute()
    const pageRoute = createRoute({
      getParentRoute: () => rootRoute,
      path: '/guide',
      component: Shrinking,
    })
    const router = createRouter({
      routeTree: rootRoute.addChildren([pageRoute]),
      history: createMemoryHistory({ initialEntries: ['/guide'] }),
    })
    render(<RouterProvider router={router} />)
    expect(await screen.findByText('VS Code guide')).toBeTruthy()
    await userEvent.click(screen.getByText('drop vscode'))
    await waitFor(() => expect(selected()).toBe('Cursor'))
    expect(screen.getByText('Cursor guide')).toBeTruthy()
  })

  it('keeps an unsaved edit in a hidden tab when keepMounted is set', async () => {
    const user = userEvent.setup()
    const rootRoute = createRootRoute()
    const pageRoute = createRoute({
      getParentRoute: () => rootRoute,
      path: '/guide',
      component: () => (
        <UrlTabs
          label="Settings"
          source={{ param: 'tab' }}
          keepMounted
          tabs={[
            { id: 'form', title: 'Form', content: <input aria-label="Name" /> },
            { id: 'repo', title: 'Repository', content: <p>Repository status</p> },
          ]}
        />
      ),
    })
    const router = createRouter({
      routeTree: rootRoute.addChildren([pageRoute]),
      history: createMemoryHistory({ initialEntries: ['/guide'] }),
    })
    render(<RouterProvider router={router} />)
    await user.type(await screen.findByRole('textbox', { name: 'Name' }), 'draft')
    await user.click(screen.getByRole('tab', { name: 'Repository' }))
    expect(await screen.findByText('Repository status')).toBeVisible()
    expect(screen.queryByRole('textbox', { name: 'Name' })).toBeNull()
    await user.click(screen.getByRole('tab', { name: 'Form' }))
    expect(await screen.findByRole('textbox', { name: 'Name' })).toHaveValue('draft')
  })
})

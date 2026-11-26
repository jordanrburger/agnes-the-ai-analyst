import {
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
  RouterProvider,
} from '@tanstack/react-router'
import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useState } from 'react'
import { afterEach, describe, expect, it } from 'vitest'
import { LeaveGuard, onlyParamsChanged } from './leaveGuard'
import { UrlTabs, type UrlTabsSource } from './UrlTabs'

const TABS = [
  { id: 'cursor', title: 'Cursor', content: <p>Cursor guide</p> },
  { id: 'vscode', title: 'VS Code', content: <p>VS Code guide</p> },
  { id: 'codex', title: 'Codex', content: <p>Codex guide</p> },
]

function buildRouter(
  initialPath: string,
  source: UrlTabsSource,
  rememberKey?: string,
  resetParams?: string[],
) {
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
        resetParams={resetParams}
      />
    ),
  })
  return createRouter({
    routeTree: rootRoute.addChildren([pageRoute]),
    history: createMemoryHistory({ initialEntries: [initialPath] }),
  })
}

function Draft() {
  const [value, setValue] = useState('')
  return (
    <>
      <input aria-label="Name" value={value} onChange={(event) => setValue(event.target.value)} />
      <LeaveGuard dirty={value !== ''} />
    </>
  )
}

function selected(): string | null {
  return screen.getByRole('tab', { selected: true }).textContent
}

afterEach(() => window.localStorage.clear())

describe('UrlTabs — query param', () => {
  it('opens the tab a deep link names', async () => {
    render(<RouterProvider router={buildRouter('/guide?tool=codex', { param: 'tool' })} />)
    await waitFor(() => expect(selected()).toBe('Codex'))
  })

  it('falls back to the default tab for a missing or unknown value', async () => {
    render(<RouterProvider router={buildRouter('/guide?tool=nope', { param: 'tool' })} />)
    await waitFor(() => expect(selected()).toBe('VS Code'))
  })

  it('writes the chosen tab to the URL and keeps the other params', async () => {
    const user = userEvent.setup()
    const router = buildRouter('/guide?view=full', { param: 'tool' })
    render(<RouterProvider router={router} />)
    await user.click(await screen.findByRole('tab', { name: 'Cursor' }))
    await waitFor(() =>
      expect(router.state.location.search).toEqual({ view: 'full', tool: 'cursor' }),
    )
    expect(selected()).toBe('Cursor')
  })

  it('drops the params a tab change invalidates', async () => {
    const user = userEvent.setup()
    const router = buildRouter('/guide?view=full&page=4', { param: 'tool' }, undefined, ['page'])
    render(<RouterProvider router={router} />)
    await user.click(await screen.findByRole('tab', { name: 'Cursor' }))
    await waitFor(() =>
      expect(router.state.location.search).toEqual({ view: 'full', tool: 'cursor' }),
    )
  })

  it('switches tabs on back and forward', async () => {
    const user = userEvent.setup()
    const router = buildRouter('/guide', { param: 'tool' })
    render(<RouterProvider router={router} />)
    await user.click(await screen.findByRole('tab', { name: 'Cursor' }))
    await user.click(screen.getByRole('tab', { name: 'Codex' }))
    await waitFor(() => expect(selected()).toBe('Codex'))
    router.history.back()
    await waitFor(() => expect(selected()).toBe('Cursor'))
    router.history.back()
    await waitFor(() => expect(selected()).toBe('VS Code'))
    router.history.forward()
    await waitFor(() => expect(selected()).toBe('Cursor'))
  })

  it('remembers the tab the reader chose', async () => {
    const user = userEvent.setup()
    render(<RouterProvider router={buildRouter('/guide', { param: 'tool' }, 'test.tool')} />)
    await user.click(await screen.findByRole('tab', { name: 'Cursor' }))
    expect(window.localStorage.getItem('test.tool')).toBe('cursor')
  })
})

describe('UrlTabs — hash', () => {
  it('writes the chosen tab to the hash and switches back on back', async () => {
    const user = userEvent.setup()
    const router = buildRouter('/guide', { hash: true })
    render(<RouterProvider router={router} />)
    await user.click(await screen.findByRole('tab', { name: 'Cursor' }))
    await waitFor(() => expect(router.state.location.hash).toBe('cursor'))
    router.history.back()
    await waitFor(() => expect(selected()).toBe('VS Code'))
  })

  it('keeps the open tab when the hash points at something else on the page', async () => {
    const user = userEvent.setup()
    const router = buildRouter('/guide', { hash: true })
    render(<RouterProvider router={router} />)
    await user.click(await screen.findByRole('tab', { name: 'Codex' }))
    await router.navigate({ href: '/guide#privacy' })
    await waitFor(() => expect(router.state.location.hash).toBe('privacy'))
    expect(selected()).toBe('Codex')
  })
})

describe('UrlTabs — changing tabs', () => {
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
    await waitFor(() => expect(selected()).toBe('Repository'))
    expect(screen.queryByRole('textbox', { name: 'Name' })).toBeNull()
    await user.click(screen.getByRole('tab', { name: 'Form' }))
    expect(await screen.findByRole('textbox', { name: 'Name' })).toHaveValue('draft')
  })

  it('stays on the tab when the leave warning is cancelled, with the button or Escape', async () => {
    const user = userEvent.setup()
    const rootRoute = createRootRoute()
    const pageRoute = createRoute({
      getParentRoute: () => rootRoute,
      path: '/guide',
      component: () => (
        <UrlTabs
          label="Workflow"
          source={{ param: 'tab' }}
          tabs={[
            { id: 'diagram', title: 'Diagram', content: <Draft /> },
            { id: 'runs', title: 'Runs', content: <p>Runs list</p> },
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
    for (const dismiss of ['button', 'Escape'] as const) {
      await user.click(screen.getByRole('tab', { name: 'Runs' }))
      const dialog = await screen.findByRole('dialog', { name: 'Leave with unsaved changes?' })
      if (dismiss === 'button')
        await user.click(within(dialog).getByRole('button', { name: 'Cancel' }))
      else await user.keyboard('{Escape}')
      await waitFor(() => expect(screen.getByRole('tab', { name: 'Runs' })).toHaveFocus())
      await act(() => new Promise((resolve) => setTimeout(resolve, 20)))
      expect(screen.queryByRole('dialog')).toBeNull()
      expect(selected()).toBe('Diagram')
      expect(router.state.location.search).toEqual({})
    }
    expect(screen.getByRole('textbox', { name: 'Name' })).toHaveValue('draft')
  })

  it('opens a tab only when it is picked, not when focus lands on it', async () => {
    const user = userEvent.setup()
    const router = buildRouter('/guide', { param: 'tool' })
    render(<RouterProvider router={router} />)
    const cursor = await screen.findByRole('tab', { name: 'Cursor' })
    act(() => cursor.focus())
    await act(() => new Promise((resolve) => setTimeout(resolve, 20)))
    expect(router.state.location.search).toEqual({})
    await user.keyboard('{Enter}')
    await waitFor(() => expect(router.state.location.search).toEqual({ tool: 'cursor' }))
  })
})

it('counts a change of view params alone as staying on the page', () => {
  const at = (search: object, pathname = '/p') => ({ pathname, search })
  expect(onlyParamsChanged(at({ step: 'a' }), at({ step: 'a', q: 'x' }), ['q'])).toBe(true)
  expect(onlyParamsChanged(at({ step: 'a' }), at({ step: 'b', q: 'x' }), ['q'])).toBe(false)
  expect(onlyParamsChanged(at({}), at({ q: 'x' }, '/other'), ['q'])).toBe(false)
})

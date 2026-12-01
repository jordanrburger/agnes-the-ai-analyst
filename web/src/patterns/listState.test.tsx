import {
  RouterProvider,
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
  useBlocker,
} from '@tanstack/react-router'
import { render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { createContext, useContext } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { useUrlSearchTerm } from './listState'

function GuardedList({ onBlock }: { onBlock: () => boolean }) {
  useBlocker({ shouldBlockFn: onBlock })
  const { term, setTerm } = useUrlSearchTerm('members_q', { pin: { open: 'g-1' } })
  return (
    <input aria-label="Search members" value={term} onChange={(e) => setTerm(e.target.value)} />
  )
}

const Count = createContext<number | undefined>(undefined)

function HoldersList() {
  const { term } = useUrlSearchTerm('holders_q', { count: useContext(Count) })
  return <output aria-label="Term">{term}</output>
}

function mountHolders(count: number | undefined) {
  const root = createRootRoute()
  const page = createRoute({
    getParentRoute: () => root,
    path: '/resources',
    component: HoldersList,
  })
  const router = createRouter({
    routeTree: root.addChildren([page]),
    history: createMemoryHistory({
      initialEntries: ['/home', '/resources?resource=r-1&holders_q=fin'],
    }),
  })
  const view = (value: number | undefined) => (
    <Count.Provider value={value}>
      <RouterProvider router={router} />
    </Count.Provider>
  )
  const { rerender } = render(view(count))
  return { router, recount: (value: number | undefined) => rerender(view(value)) }
}

function mount(onBlock: () => boolean) {
  const root = createRootRoute()
  const page = createRoute({
    getParentRoute: () => root,
    path: '/admin/access',
    component: () => <GuardedList onBlock={onBlock} />,
  })
  const router = createRouter({
    routeTree: root.addChildren([page]),
    history: createMemoryHistory({ initialEntries: ['/admin/access?q=fin'] }),
  })
  render(<RouterProvider router={router} />)
  return router
}

describe('useUrlSearchTerm', () => {
  it('keeps the term in the URL past a leave guard, pinned to the record it filters', async () => {
    const onBlock = vi.fn(() => true)
    const router = mount(onBlock)
    await userEvent.type(await screen.findByLabelText('Search members'), 'ada')
    await waitFor(() =>
      expect(router.state.location.search).toEqual({ q: 'fin', members_q: 'ada', open: 'g-1' }),
    )
    expect(onBlock).not.toHaveBeenCalled()
  })
})

describe('useUrlSearchTerm over an emptied collection', () => {
  it('keeps the term while the list loads and while it has records', async () => {
    const { router, recount } = mountHolders(undefined)
    expect(await screen.findByLabelText('Term')).toHaveTextContent('fin')
    recount(2)
    expect(screen.getByLabelText('Term')).toHaveTextContent('fin')
    expect(router.state.location.search).toEqual({ resource: 'r-1', holders_q: 'fin' })
  })

  it('drops the term from the URL, without a history entry, once the loaded list is empty', async () => {
    const { router, recount } = mountHolders(undefined)
    await screen.findByLabelText('Term')
    const entries = router.history.length
    recount(0)
    await waitFor(() => expect(router.state.location.search).toEqual({ resource: 'r-1' }))
    expect(screen.getByLabelText('Term')).toHaveTextContent('')
    expect(router.history.length).toBe(entries)
  })
})

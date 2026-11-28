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
import { describe, expect, it, vi } from 'vitest'
import { useUrlSearchTerm } from './listState'

function GuardedList({ onBlock }: { onBlock: () => boolean }) {
  useBlocker({ shouldBlockFn: onBlock })
  const { term, setTerm } = useUrlSearchTerm('members_q', { pin: { open: 'g-1' } })
  return (
    <input aria-label="Search members" value={term} onChange={(e) => setTerm(e.target.value)} />
  )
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

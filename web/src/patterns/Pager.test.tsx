import {
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
  RouterProvider,
} from '@tanstack/react-router'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { Pager } from './Pager'

async function renderAt(
  path: string,
  page: number,
  totalPages: number,
  range?: { total: number; pageSize: number; noun?: string; reachable?: number },
) {
  const rootRoute = createRootRoute()
  const route = createRoute({
    getParentRoute: () => rootRoute,
    path: '/notes',
    component: () => (
      <>
        <p>Notes</p>
        {range ? (
          <Pager label="Pages" page={page} range={range} />
        ) : (
          <Pager label="Pages" page={page} totalPages={totalPages} />
        )}
      </>
    ),
  })
  const router = createRouter({
    routeTree: rootRoute.addChildren([route]),
    history: createMemoryHistory({ initialEntries: [path] }),
  })
  render(<RouterProvider router={router} />)
  await screen.findByText('Notes')
  return router
}

describe('Pager', () => {
  it('moves to the next and previous page through the URL and keeps other params', async () => {
    const forward = await renderAt('/notes?q=a&page=2', 2, 4)
    const [, next] = screen.getAllByRole('link')
    fireEvent.click(next!)
    await waitFor(() => expect(forward.state.location.search).toEqual({ q: 'a', page: 3 }))
  })

  it('drops the page param when going back to the first page', async () => {
    const back = await renderAt('/notes?q=a&page=2', 2, 4)
    const [previous] = screen.getAllByRole('link')
    fireEvent.click(previous!)
    await waitFor(() => expect(back.state.location.search).toEqual({ q: 'a' }))
  })

  it('offers only a way forward on the first page', async () => {
    await renderAt('/notes', 1, 2)
    expect(screen.getAllByRole('link')).toHaveLength(1)
  })

  it('stops at the last page the server can still serve', async () => {
    await renderAt('/notes?page=5', 5, 0, { total: 1204, pageSize: 100, reachable: 500 })
    expect(screen.getAllByRole('link')).toHaveLength(1)
  })

  it('counts its pages from the server total when given a range', async () => {
    const forward = await renderAt('/notes?page=12', 12, 0, { total: 1204, pageSize: 100 })
    const links = screen.getAllByRole('link')
    expect(links).toHaveLength(2)
    fireEvent.click(links[1]!)
    await waitFor(() => expect(forward.state.location.search).toEqual({ page: 13 }))
  })

  it('stops at the last page of the server total', async () => {
    await renderAt('/notes?page=13', 13, 0, { total: 1204, pageSize: 100 })
    expect(screen.getAllByRole('link')).toHaveLength(1)
  })

  it('draws nothing for a single page', async () => {
    await renderAt('/notes', 1, 1)
    expect(screen.queryByRole('navigation')).not.toBeInTheDocument()
  })
})

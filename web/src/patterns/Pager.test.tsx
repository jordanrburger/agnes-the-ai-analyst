import {
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
  RouterProvider,
} from '@tanstack/react-router'
import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { Pager } from './Pager'

async function renderAt(path: string, page: number, totalPages: number) {
  const rootRoute = createRootRoute()
  const route = createRoute({
    getParentRoute: () => rootRoute,
    path: '/notes',
    component: () => (
      <>
        <p>Notes</p>
        <Pager label="Pages" page={page} totalPages={totalPages} />
      </>
    ),
  })
  const router = createRouter({
    routeTree: rootRoute.addChildren([route]),
    history: createMemoryHistory({ initialEntries: [path] }),
  })
  render(<RouterProvider router={router} />)
  await screen.findByText('Notes')
}

describe('Pager', () => {
  it('links to the neighbouring pages through the URL param and keeps other params', async () => {
    await renderAt('/notes?q=a&page=2', 2, 4)
    expect(screen.getByText('Page 2 of 4')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: '← Previous' })).toHaveAttribute('href', '/notes?q=a')
    expect(screen.getByRole('link', { name: 'Next →' })).toHaveAttribute(
      'href',
      '/notes?q=a&page=3',
    )
  })

  it('offers no previous link on the first page', async () => {
    await renderAt('/notes', 1, 2)
    expect(screen.queryByRole('link', { name: '← Previous' })).not.toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Next →' })).toBeInTheDocument()
  })

  it('draws nothing for a single page', async () => {
    await renderAt('/notes', 1, 1)
    expect(screen.queryByRole('navigation')).not.toBeInTheDocument()
  })
})

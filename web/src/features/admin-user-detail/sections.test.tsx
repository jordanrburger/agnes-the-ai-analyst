import {
  createMemoryHistory,
  createRootRoute,
  createRouter,
  RouterProvider,
} from '@tanstack/react-router'
import { render, screen } from '@testing-library/react'
import type { ReactNode } from 'react'
import { describe, expect, it } from 'vitest'
import { relatedViewsSection } from './sections'

function renderInRouter(body: ReactNode) {
  const rootRoute = createRootRoute({ component: () => <>{body}</> })
  const router = createRouter({
    routeTree: rootRoute,
    history: createMemoryHistory({ initialEntries: ['/admin/users/u%201'] }),
  })
  return render(<RouterProvider router={router} />)
}

describe('relatedViewsSection', () => {
  it("links to this person's Adoption page, Access and Tokens", async () => {
    renderInRouter(relatedViewsSection('u 1', 'Agnes').body)
    expect((await screen.findByRole('link', { name: 'Adoption' })).getAttribute('href')).toBe(
      '/admin/adoption/users/u%201',
    )
    expect(screen.getByRole('link', { name: 'Access' }).getAttribute('href')).toBe('/admin/access')
    expect(screen.getByRole('link', { name: 'Tokens' }).getAttribute('href')).toBe('/admin/tokens')
  })
})

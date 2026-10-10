import {
  createMemoryHistory,
  createRootRoute,
  createRouter,
  RouterProvider,
} from '@tanstack/react-router'
import { render, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { SideNav, SideNavPage } from './SideNavPage'

function renderPage() {
  const rootRoute = createRootRoute({
    component: () => (
      <SideNavPage
        nav={
          <SideNav
            title="Workspace settings"
            current="chat"
            items={[
              { id: 'overview', label: 'Overview', href: '/', count: 2, countLabel: 'to look at' },
              { id: 'chat', label: 'Chat', href: '/chat', separated: true },
            ]}
          />
        }
      >
        <p>Content</p>
      </SideNavPage>
    ),
  })
  const router = createRouter({
    routeTree: rootRoute,
    history: createMemoryHistory({ initialEntries: ['/'] }),
  })
  return render(<RouterProvider router={router} />)
}

describe('SideNavPage', () => {
  it('marks the current section', async () => {
    renderPage()
    const nav = await screen.findByRole('navigation', { name: 'Workspace settings' })
    expect(within(nav).getByRole('link', { name: /Chat/ })).toHaveAttribute('aria-current', 'page')
  })
})

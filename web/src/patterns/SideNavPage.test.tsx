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
  it('marks the current section and shows counts only where something needs a look', async () => {
    renderPage()
    const nav = await screen.findByRole('navigation', { name: 'Workspace settings' })
    expect(within(nav).getByRole('link', { name: /Chat/ })).toHaveAttribute('aria-current', 'page')
    expect(within(nav).getByRole('link', { name: /Overview/ })).toHaveTextContent('2 to look at')
  })

  it('moves the site footer into the content column and puts it back on leaving', async () => {
    const home = document.createElement('div')
    const footer = document.createElement('footer')
    footer.className = 'site-footer'
    home.appendChild(footer)
    document.body.appendChild(home)
    const view = renderPage()
    await screen.findByText('Content')
    expect(footer.parentElement?.className).toBe('sidenav-page__footer')
    view.unmount()
    expect(footer.parentElement).toBe(home)
    home.remove()
  })
})

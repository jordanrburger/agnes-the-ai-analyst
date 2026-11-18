import { TooltipProvider } from '@keboola/design'
import {
  createMemoryHistory,
  createRootRoute,
  createRouter,
  RouterProvider,
} from '@tanstack/react-router'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, onTestFinished, vi } from 'vitest'
import { ViewTabs, type ViewPlace, type ViewTab, type ViewTabsProps } from './ViewTabs'

const VIEWS: ViewTab[] = [
  { id: 'all', label: 'All', count: 48, href: '/all' },
  { id: 'mine', label: 'Mine', href: '/mine' },
  { id: 'v1', label: 'Pricing drafts', href: '/v1', saved: true, changed: true },
]

const PLACES: ViewPlace[] = [
  { id: 'trash', label: 'Trash', icon: <svg data-testid="trash-icon" />, href: '/trash' },
]

async function mount(props: Partial<ViewTabsProps> = {}) {
  const history = createMemoryHistory({ initialEntries: ['/'] })
  const router = createRouter({
    routeTree: createRootRoute({
      component: () => (
        <TooltipProvider>
          <ViewTabs views={VIEWS} activeId="all" {...props} />
        </TooltipProvider>
      ),
    }),
    history,
  })
  render(<RouterProvider router={router} />)
  await screen.findByRole('navigation', { name: 'Views' })
  return history
}

describe('ViewTabs', () => {
  it('shows each view as a link with its count and marks the open one', async () => {
    await mount()
    const all = screen.getByRole('link', { name: /^All/ })
    expect(all).toHaveAttribute('aria-current', 'page')
    expect(within(all).getByText('48')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Mine' })).not.toHaveAttribute('aria-current')
  })

  it('flags a saved view whose filters changed', async () => {
    await mount()
    expect(screen.getByRole('img', { name: 'Pricing drafts has unsaved changes' })).toBeVisible()
  })

  it('puts places after a divider with their icon', async () => {
    await mount({ places: PLACES, activeId: null, activePlaceId: 'trash' })
    const trash = screen.getByRole('link', { name: /Trash/ })
    expect(trash).toHaveAttribute('aria-current', 'page')
    expect(within(trash).getByTestId('trash-icon')).toBeInTheDocument()
  })

  it('names the open place in the new look even when the other places are icons', async () => {
    document.documentElement.dataset.look = 'next'
    onTestFinished(() => {
      delete document.documentElement.dataset.look
    })
    await mount({
      places: [...PLACES, { id: 'systems', label: 'Systems', icon: <svg />, href: '/systems' }],
      compact: true,
      activeId: null,
      activePlaceId: 'trash',
    })
    expect(screen.getByRole('link', { name: 'Trash' })).toHaveTextContent('Trash')
    expect(screen.getByRole('link', { name: 'Systems' })).toHaveTextContent('')
  })

  it('navigates through the router on a plain click', async () => {
    const history = await mount()
    await userEvent.click(screen.getByRole('link', { name: 'Mine' }))
    expect(history.location.pathname).toBe('/mine')
  })

  it('hands the pick to onSelect instead of navigating when given one', async () => {
    const onSelect = vi.fn()
    const history = await mount({ onSelect, places: PLACES })
    await userEvent.click(screen.getByRole('link', { name: 'Mine' }))
    await userEvent.click(screen.getByRole('link', { name: /Trash/ }))
    expect(onSelect.mock.calls).toEqual([
      ['mine', 'view'],
      ['trash', 'place'],
    ])
    expect(history.location.pathname).toBe('/')
  })

  it('offers + only with onNew, and edit for the open saved view only with onEdit', async () => {
    const onNew = vi.fn()
    const onEdit = vi.fn()
    await mount({ onNew, onEdit, activeId: 'v1' })
    await userEvent.click(screen.getByRole('button', { name: 'New view' }))
    await userEvent.click(screen.getByRole('button', { name: 'Edit view Pricing drafts' }))
    expect(onNew).toHaveBeenCalledOnce()
    expect(onEdit).toHaveBeenCalledWith('v1')
  })

  it('has no + without onNew', async () => {
    await mount()
    expect(screen.queryByRole('button', { name: 'New view' })).not.toBeInTheDocument()
  })
})

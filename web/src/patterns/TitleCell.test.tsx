import {
  createMemoryHistory,
  createRootRoute,
  createRouter,
  RouterProvider,
} from '@tanstack/react-router'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { TitleCell, type TitleCellProps } from './TitleCell'

async function mount(props: TitleCellProps) {
  const history = createMemoryHistory({ initialEntries: ['/'] })
  const router = createRouter({
    routeTree: createRootRoute({ component: () => <TitleCell {...props} /> }),
    history,
  })
  render(<RouterProvider router={router} />)
  await screen.findByRole('link')
  return history
}

describe('TitleCell', () => {
  it('links the title in-app and shows the description once, in full on hover', async () => {
    const history = await mount({
      href: '/admin/improvement/proposals/p-1',
      title: 'Won deals',
      badge: <span>Memory · Update</span>,
      description: '  A deal is won only when is_won is true.  ',
    })
    const link = screen.getByRole('link', { name: 'Won deals' })
    expect(link).toHaveAttribute('href', '/admin/improvement/proposals/p-1')
    expect(screen.getByText('Memory · Update')).toBeInTheDocument()
    expect(screen.getByText('A deal is won only when is_won is true.')).toHaveAttribute(
      'title',
      'A deal is won only when is_won is true.',
    )
    await userEvent.click(link)
    expect(history.location.pathname).toBe('/admin/improvement/proposals/p-1')
  })

  it('renders no description line for a blank description', async () => {
    await mount({ href: '/x', title: 'Only a title', description: '   ' })
    expect(screen.getByRole('link').parentElement?.parentElement?.childElementCount).toBe(1)
  })
})

import {
  createMemoryHistory,
  createRootRoute,
  createRouter,
  RouterProvider,
} from '@tanstack/react-router'
import { fireEvent, render, screen } from '@testing-library/react'
import type { ReactNode } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { BudgetBody, budgetActions, relatedViewsSection } from './sections'
import type { DailyBudget } from './types'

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

describe('BudgetBody', () => {
  it("offers extra budget once, from the note, when today's budget is spent", async () => {
    const data: DailyBudget = {
      user_id: 'u1',
      day: '2026-11-26',
      resets_at: '2026-11-27T00:00:00Z',
      daily_cap_usd: 20,
      topup_usd: 0,
      effective_cap_usd: 20,
      spent_today_usd: 21.5,
      topup: null,
    }
    const onEdit = vi.fn()
    const props = {
      budget: { data, isPending: false, isError: false },
      busy: false,
      onEdit,
      onRetry: vi.fn(),
    }
    renderInRouter(<BudgetBody {...props} />)
    expect(await screen.findByText("They have used today's AI budget")).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Add extra budget' }))
    expect(onEdit).toHaveBeenCalledOnce()
    expect(budgetActions(props)).toBeUndefined()
  })
})

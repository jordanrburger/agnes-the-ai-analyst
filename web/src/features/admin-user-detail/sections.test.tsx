import {
  createMemoryHistory,
  createRootRoute,
  createRouter,
  RouterProvider,
} from '@tanstack/react-router'
import { fireEvent, render, screen } from '@testing-library/react'
import type { ReactNode } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { SETTLED_TONES } from '../../patterns/statusWords'
import { BudgetBody, budgetActions, relatedViewsSection, tokenStatus } from './sections'
import type { UserToken } from './types'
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
    fireEvent.click(await screen.findByRole('button', { name: 'Add extra budget' }))
    expect(onEdit).toHaveBeenCalledOnce()
    expect(budgetActions(props)).toBeUndefined()
  })
})

describe('tokenStatus', () => {
  const now = Date.parse('2026-11-30T00:00:00Z')
  const token = (patch: Partial<UserToken>) =>
    ({ revoked_at: null, expires_at: null, ...patch }) as UserToken
  it('leaves an active token unmarked and marks a revoked or expired one', () => {
    expect(SETTLED_TONES.has(tokenStatus(token({}), now).tone)).toBe(true)
    expect(SETTLED_TONES.has(tokenStatus(token({ revoked_at: '2026-11-01' }), now).tone)).toBe(
      false,
    )
    expect(SETTLED_TONES.has(tokenStatus(token({ expires_at: '2026-11-01' }), now).tone)).toBe(
      false,
    )
  })
})

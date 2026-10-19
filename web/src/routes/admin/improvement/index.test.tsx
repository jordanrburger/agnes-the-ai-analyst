import { screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import {
  followLink,
  json,
  proposal,
  renderAt,
  stubFetch,
} from '../../../features/improvement/testing/harness'

stubFetch()

describe('/admin/improvement', () => {
  it('lists waiting proposals, each linking to its page', async () => {
    const router = renderAt(
      '/admin/improvement',
      {
        'GET /api/memory/proposals': () =>
          json({
            proposals: [
              proposal(),
              proposal({ id: 'prop_2', title: 'Fiscal year', status: 'applied' }),
            ],
          }),
      },
      { isAdmin: false },
    )
    await screen.findByRole('link', { name: 'Bench' })
    expect(screen.queryByRole('link', { name: 'Fiscal year' })).not.toBeInTheDocument()
    expect(await followLink(router, 'Bench')).toBe('/admin/improvement/proposals/prop_1')
  })

  it('opens filtered to proposals whose checks could not run when the overview links here', async () => {
    const evaluation = (reason: string) => ({
      id: `ev_${reason}`,
      status: 'unverified',
      reason,
      baseline_rate: null,
      candidate_rate: null,
      finished_at: '2026-10-10T10:00:00Z',
    })
    renderAt(
      '/admin/improvement?f=%7B%22check%22%3A%5B%22Couldn%27t%20check%22%5D%7D',
      {
        'GET /api/memory/proposals': () =>
          json({
            proposals: [
              proposal({
                id: 'prop_error',
                title: 'Errored run',
                status: 'unverified',
                evaluation: evaluation('error'),
              }),
              proposal({
                id: 'prop_budget',
                title: 'Spent budget',
                status: 'unverified',
                evaluation: evaluation('budget_exhausted'),
              }),
              proposal({
                id: 'prop_nolift',
                title: 'No lift',
                status: 'unverified',
                evaluation: evaluation('no_lift'),
              }),
              proposal({
                id: 'prop_regression',
                title: 'Regression',
                status: 'unverified',
                evaluation: evaluation('regression'),
              }),
              proposal({ id: 'prop_unchecked', title: 'Unchecked' }),
            ],
          }),
      },
      { isAdmin: false },
    )
    await screen.findByRole('link', { name: 'Errored run' })
    expect(screen.getByRole('link', { name: 'Spent budget' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'No lift' })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Regression' })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Unchecked' })).not.toBeInTheDocument()
  })
})

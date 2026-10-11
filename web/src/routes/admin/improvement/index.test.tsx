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
})

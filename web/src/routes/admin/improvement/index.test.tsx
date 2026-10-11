import { screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { json, proposal, renderAt, stubFetch } from '../../../features/improvement/testing/harness'

stubFetch()

describe('/admin/improvement', () => {
  it('lists waiting proposals, each linking to its page', async () => {
    renderAt(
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
    const link = await screen.findByRole('link', { name: 'Bench' })
    expect(link).toHaveAttribute('href', '/admin/improvement/proposals/prop_1')
    expect(screen.queryByRole('link', { name: 'Fiscal year' })).not.toBeInTheDocument()
  })
})

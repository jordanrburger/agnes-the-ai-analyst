import { screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import {
  item,
  json,
  proposal,
  renderAt,
  stubFetch,
} from '../../../features/improvement/testing/harness'

stubFetch()

describe('/admin/improvement/conflicts', () => {
  it('lists an open conflict with the items it involves', async () => {
    renderAt('/admin/improvement/conflicts', {
      'GET /api/memory/proposals': () =>
        json({
          proposals: [
            proposal({
              action: 'resolve_conflict',
              title: 'Gift cards',
              target_id: 'mitem_1',
              conflict_item_ids: ['mitem_2'],
            }),
          ],
        }),
      'GET /api/memory/items/mitem_1': () => json({ ...item(), revisions: [], evidence: [] }),
      'GET /api/memory/items/mitem_2': () =>
        json({
          ...item({ id: 'mitem_2', title: 'Gift card revenue' }),
          revisions: [],
          evidence: [],
        }),
    })
    expect(await screen.findByRole('link', { name: 'Gift cards' })).toHaveAttribute(
      'href',
      '/admin/improvement/proposals/prop_1',
    )
    expect(await screen.findByText('Bench · Gift card revenue')).toBeInTheDocument()
  })
})

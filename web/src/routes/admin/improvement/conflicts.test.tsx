import { screen, waitFor } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import {
  followLink,
  item,
  json,
  proposal,
  renderAt,
  stubFetch,
} from '../../../features/improvement/testing/harness'

stubFetch()

describe('/admin/improvement/conflicts', () => {
  it('lists an open conflict with the items it involves', async () => {
    const router = renderAt('/admin/improvement/conflicts', {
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
    expect(await screen.findByText('Bench · Gift card revenue')).toBeInTheDocument()
    expect(await followLink(router, 'Gift cards')).toBe('/admin/improvement/proposals/prop_1')
  })

  it('opens Review filtered to conflicts, naming the items involved, when Improvement has five tabs', async () => {
    const router = renderAt(
      '/admin/improvement/conflicts?view=settled',
      {
        'GET /api/memory/proposals': () =>
          json({
            proposals: [
              proposal({
                action: 'resolve_conflict',
                status: 'applied',
                title: 'Gift cards',
                target_id: 'mitem_1',
                conflict_item_ids: ['mitem_2', 'mitem_3'],
                conflict_items: [
                  { id: 'mitem_1', title: 'Bench' },
                  { id: 'mitem_2', title: 'Gift card revenue' },
                  { id: 'mitem_3', title: null },
                ],
              }),
            ],
          }),
      },
      { isAdmin: true, memoryReview: { curator: true, metric_owner: false, five_tabs: true } },
    )
    await waitFor(() => expect(router.state.location.pathname).toBe('/admin/improvement'))
    expect(router.state.location.search).toMatchObject({
      view: 'applied',
      f: { action: ['Resolve conflict'] },
    })
    expect(
      await screen.findByText('Bench · Gift card revenue · 1 item outside your domains'),
    ).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Conflicts' })).toBeNull()
  })
})

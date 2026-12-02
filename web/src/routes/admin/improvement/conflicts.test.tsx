import { screen, waitFor } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { json, proposal, renderAt, stubFetch } from '../../../features/improvement/testing/harness'

stubFetch()

describe('/admin/improvement/conflicts', () => {
  it('opens Review filtered to conflicts, naming the items involved', async () => {
    const router = renderAt('/admin/improvement/conflicts?view=settled', {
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
    })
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

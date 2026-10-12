import { screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { item, json, renderAt, stubFetch } from '../../../../features/improvement/testing/harness'

stubFetch()

describe('/admin/improvement/items/$item_id', () => {
  it('shows the usage totals of an item', async () => {
    renderAt('/admin/improvement/items/mitem_1', {
      'GET /api/memory/items/mitem_1': () => json({ ...item(), revisions: [], evidence: [] }),
      'GET /api/memory/checks': () => json({ checks: [] }),
      'GET /api/memory/items/mitem_1/usage': () =>
        json({
          usage: [
            {
              source: 'chat',
              thread_id: 't-1',
              revision: 1,
              kind: 'delivered',
              user_id: 'u1',
              first_seen_at: '2026-10-10T09:00:00Z',
              task_succeeded: true,
              outcome_type: 'answered',
            },
          ],
          totals: { conversations: 3, delivered: 2, retrieved: 1, succeeded: 1, with_facets: 2 },
        }),
    })
    const totals = within(await screen.findByLabelText('Usage totals'))
    expect(totals.getByText('3')).toBeInTheDocument()
    expect(totals.getByText('1 of 2')).toBeInTheDocument()
  })
})

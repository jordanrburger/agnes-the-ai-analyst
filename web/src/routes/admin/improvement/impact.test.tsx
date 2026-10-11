import { screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { json, renderAt, stubFetch } from '../../../features/improvement/testing/harness'

stubFetch()

const IMPACT = {
  days: 14,
  corpus: 'chat',
  proposals_created: 12,
  proposals_open: 3,
  share_approved: 0.75,
  share_verified: 0.5,
  items_delivered: 7,
  conversations_attributed: 9,
  attributed_success_rate: 0.8,
  comparison: {
    basis: 'all_conversations',
    unattributed_conversations: 40,
    unattributed_success_rate: 0.6,
  },
  topics: [],
}

describe('/admin/improvement/impact', () => {
  it('shows the five criterion-7 numbers for the window', async () => {
    renderAt('/admin/improvement/impact?days=14', {
      'GET /api/memory/impact': () => json(IMPACT),
    })
    const strip = (await screen.findByText('9 (80% succeeded)')).closest('dl')
    const values = Array.from(strip?.querySelectorAll('dd') ?? [], (dd) => dd.textContent)
    expect(values).toEqual(['12', '75%', '50%', '7', '9 (80% succeeded)'])
  })
})

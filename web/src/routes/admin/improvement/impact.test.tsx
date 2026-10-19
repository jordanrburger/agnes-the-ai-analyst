import { screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { json, renderAt, stubFetch } from '../../../features/improvement/testing/harness'

stubFetch()

const IMPACT = {
  days: 14,
  corpus: 'chat',
  proposals_created: 12,
  proposals_open: 3,
  proposals_decided: 8,
  proposals_applied: 6,
  proposals_checked: 4,
  proposals_verified: 2,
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
  it('shows the shares it computes for the window', async () => {
    renderAt('/admin/improvement/impact?days=14', {
      'GET /api/memory/impact': () => json(IMPACT),
    })
    for (const value of [
      '75% (6 of 8 decided)',
      '2 of 4 checked',
      '9 (80% succeeded)',
      'Items that reached a conversation',
    ]) {
      expect(await screen.findByText(value)).toBeTruthy()
    }
  })

  it('shows the count instead of a percentage while the sample is small', async () => {
    renderAt('/admin/improvement/impact?days=14', {
      'GET /api/memory/impact': () =>
        json({ ...IMPACT, proposals_decided: 1, proposals_applied: 1, share_approved: 1 }),
    })
    expect(await screen.findByText('1 of 1 decided')).toBeTruthy()
  })

  it('says nothing was decided or checked rather than showing 0%', async () => {
    renderAt('/admin/improvement/impact?days=14', {
      'GET /api/memory/impact': () =>
        json({
          ...IMPACT,
          proposals_decided: 0,
          proposals_applied: 0,
          proposals_checked: 0,
          proposals_verified: 0,
          share_approved: null,
          share_verified: null,
          conversations_attributed: 0,
          attributed_success_rate: null,
        }),
    })
    expect(await screen.findByText('None decided yet')).toBeTruthy()
    expect(screen.getByText('None checked yet')).toBeTruthy()
    expect(screen.getByText('None yet')).toBeTruthy()
    expect(screen.queryByText(/(^|\s)0%/)).toBeNull()
  })

  it('links to how to turn topic grouping on when conversations are not grouped', async () => {
    renderAt('/admin/improvement/impact?days=14', {
      'GET /api/memory/impact': () => json(IMPACT),
    })
    expect(await screen.findByRole('link', { name: 'How to turn it on' })).toBeTruthy()
  })
})

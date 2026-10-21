import { screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { json, renderAt, stubFetch } from '../../../features/improvement/testing/harness'

stubFetch()

const IMPACT = {
  days: 14,
  corpora: [
    {
      corpus: 'chat',
      attributable: true,
      conversations: 49,
      conversations_attributed: 9,
      attributed_success_rate: 0.8,
    },
    {
      corpus: 'analyst',
      attributable: false,
      conversations: 5,
      conversations_attributed: 0,
      attributed_success_rate: null,
    },
  ],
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
  categories: [],
  themes: [],
}

describe('/admin/improvement/impact', () => {
  it('shows the shares it computes for the window', async () => {
    renderAt('/admin/improvement/impact?days=14', {
      'GET /api/memory/impact': () => json(IMPACT),
    })
    for (const value of ['75% (6 of 8 decided)', '2 of 4 checked', '9 (80% succeeded)']) {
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
    expect(await screen.findByRole('link', { name: /how to fix/i })).toBeTruthy()
  })

  it('says when analyst conversations are not attributable yet', async () => {
    renderAt('/admin/improvement/impact?days=14', {
      'GET /api/memory/impact': () => json(IMPACT),
    })
    expect(
      await screen.findByText(/Analyst conversations \(5\) are not attributable yet/),
    ).toBeTruthy()
  })

  it('groups success by Conversation Theme, Category and Topic', async () => {
    const node = {
      parent_id: null,
      attributed: 2,
      attributed_succeeded: 1,
      attributed_success_rate: 0.5,
      unattributed: 3,
      unattributed_succeeded: 1,
      unattributed_success_rate: 1 / 3,
    }
    renderAt('/admin/improvement/impact?days=14', {
      'GET /api/memory/impact': () =>
        json({
          ...IMPACT,
          comparison: { ...IMPACT.comparison, basis: 'same_topics' },
          themes: [{ ...node, node_id: 'th', name: 'Analytics' }],
          categories: [{ ...node, node_id: 'ca', name: 'Reporting' }],
          topics: [{ ...node, node_id: 'to', name: 'Bench questions' }],
        }),
    })
    for (const label of ['Conversation Themes', 'Conversation Categories', 'Conversation Topics']) {
      expect(await screen.findByText(label)).toBeTruthy()
    }
    expect(screen.getByText('Reporting')).toBeTruthy()
  })
})

import { screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { json, renderAt, stubFetch } from '../../../features/improvement/testing/harness'

stubFetch()

const PIPELINE = {
  days: 7,
  stages: [
    {
      kind: 'corporate-memory-recheck',
      counts: { queued: 0, running: 0 },
      recent: [
        {
          status: 'done',
          created_at: '2026-10-10T09:00:00Z',
          finished_at: '2026-10-10T09:05:00Z',
          error: null,
          summary: { checked: 2 },
        },
      ],
    },
  ],
  cost: [{ purpose: 'memory_check_run', calls: 4, cost_usd: 0.4 }],
  check_budget_usd: 5,
  check_spent_today_usd: 0.4,
  signals: { by_kind: { user_taught: 3 }, by_origin: { session_analysis: 3 } },
  judgement: [
    { signal_kind: 'user_taught', approved_as_is: 2, approved_edited: 1, rejected: 1, open: 4 },
  ],
  embeddings: { available: false, fallback: 'lexical' },
  kai: { active: 1, withdrawn: 0 },
  captures: {
    refs: 3,
    stored: 2,
    questions: 0,
    dropped: { quote_not_in_user_turn: 1 },
    pending: 0,
    abandoned: 0,
    untracked: 0,
    pending_conversations: 0,
    abandoned_conversations: 0,
  },
  unbacked_evidence: { count: 0, proposals: [] },
}

describe('/admin/improvement/health', () => {
  it('shows the approval share it computes for each kind of signal', async () => {
    renderAt('/admin/improvement/health', { 'GET /api/memory/pipeline': () => json(PIPELINE) })
    expect(await screen.findByText('75%')).toBeTruthy()
  })
})

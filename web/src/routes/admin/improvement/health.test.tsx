import { screen, waitFor } from '@testing-library/react'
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
  proposals_open: 3,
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

const IMPACT = {
  days: 14,
  corpora: [],
  proposals_created: 12,
  proposals_open: 3,
  proposals_decided: 8,
  proposals_applied: 6,
  proposals_checked: 4,
  proposals_verified: 2,
  share_approved: 0.75,
  share_verified: 0.5,
  items_delivered: 7,
  conversations_attributed: 0,
  attributed_success_rate: null,
  comparison: {
    basis: 'same_topics',
    unattributed_conversations: 0,
    unattributed_success_rate: null,
  },
  topics: [],
  categories: [],
  themes: [],
}

function render(overrides: Record<string, unknown> = {}, path = '/admin/improvement/health') {
  renderAt(path, { 'GET /api/memory/pipeline': () => json({ ...PIPELINE, ...overrides }) })
}

describe('/admin/improvement/health', () => {
  it('shows each open proposal once, from the distinct count and not the per-kind rows', async () => {
    render({ proposals_open: 9 })
    expect(await screen.findByText('9')).toBeTruthy()
  })

  it('shows the approval share with the decisions behind it', async () => {
    render()
    expect(await screen.findByText('3 of 4 approved')).toBeTruthy()
  })

  it('names jobs and cost purposes in plain words and labels the cost window', async () => {
    render({
      cost: [
        { purpose: 'memory_check_run', calls: 4, cost_usd: 0.4 },
        { purpose: null, calls: 1, cost_usd: 0.1 },
        { purpose: 'brand_new_purpose', calls: 1, cost_usd: 0.1 },
      ],
    })
    expect(await screen.findByText('Memory re-checks')).toBeTruthy()
    expect(screen.getByText('Running memory checks')).toBeTruthy()
    expect(screen.getByText('Other memory work')).toBeTruthy()
    expect(screen.getByText('brand new purpose')).toBeTruthy()
    expect(screen.getByText('$0.60')).toBeTruthy()
  })

  it('shows a finished job as Finished with its time, not the raw status', async () => {
    render()
    expect(await screen.findByText('Finished')).toBeTruthy()
    expect(screen.queryByText('done')).toBeNull()
  })

  it('shows the error only for a failed run, and a running job as Running', async () => {
    render({
      stages: [
        {
          kind: 'corporate-memory-improve',
          counts: { queued: 0, running: 0 },
          recent: [
            {
              status: 'failed',
              created_at: '2026-10-10T09:00:00Z',
              finished_at: null,
              error: 'boom\ntrace',
              summary: {},
            },
          ],
        },
        {
          kind: 'corporate-memory-check',
          counts: { queued: 0, running: 1 },
          recent: [
            {
              status: 'running',
              created_at: '2026-10-10T09:00:00Z',
              finished_at: null,
              error: 'stale',
              summary: {},
            },
          ],
        },
        { kind: 'session-facets', counts: {}, recent: [] },
      ],
    })
    expect(await screen.findByText('Failed')).toBeTruthy()
    expect(screen.getByText('boom')).toBeTruthy()
    expect(screen.queryByText(/stale/)).toBeNull()
    expect(screen.getByText('Running')).toBeTruthy()
    expect(screen.getByText('No run in this window')).toBeTruthy()
  })

  it('says nothing was decided instead of showing 0% when the denominator is zero', async () => {
    render({
      judgement: [
        { signal_kind: 'user_taught', approved_as_is: 0, approved_edited: 0, rejected: 0, open: 2 },
      ],
    })
    expect(await screen.findByText('None decided')).toBeTruthy()
    expect(screen.queryByText(/(^|\s)0%/)).toBeNull()
  })

  it('explains the keyword-only fallback with a link to turn embeddings on', async () => {
    render()
    expect(await screen.findByRole('link', { name: /how to fix/i })).toBeTruthy()
  })

  it('shows no fallback note when embeddings are on', async () => {
    render({ embeddings: { available: true, fallback: null }, proposals_open: 9 })
    expect(await screen.findByText('9')).toBeTruthy()
    expect(screen.queryByRole('link', { name: /how to fix/i })).toBeNull()
  })

  it('names the window in the empty states for the selected window', async () => {
    render({ stages: [], cost: [] }, '/admin/improvement/health?days=30')
    expect(await screen.findByText('No job has run in the last 30 days.')).toBeTruthy()
  })

  it('shows Is it running and Is it helping under one window when Improvement has five tabs', async () => {
    renderAt(
      '/admin/improvement/health',
      {
        'GET /api/memory/pipeline': () => json(PIPELINE),
        'GET /api/memory/impact': () => json(IMPACT),
      },
      { isAdmin: true, memoryReview: { curator: true, metric_owner: false, five_tabs: true } },
    )
    expect(await screen.findByRole('heading', { name: 'Is it running' })).toBeTruthy()
    expect(screen.getByRole('heading', { name: 'Is it helping' })).toBeTruthy()
    expect(await screen.findByText('75% (6 of 8 decided)')).toBeTruthy()
    expect(screen.getByText('Signals stored, last 14 days')).toBeTruthy()
  })

  it('sends an Impact link to the Is it helping section when Improvement has five tabs', async () => {
    const router = renderAt(
      '/admin/improvement/impact?days=30',
      {
        'GET /api/memory/pipeline': () => json(PIPELINE),
        'GET /api/memory/impact': () => json(IMPACT),
      },
      { isAdmin: true, memoryReview: { curator: true, metric_owner: false, five_tabs: true } },
    )
    await waitFor(() => expect(router.state.location.pathname).toBe('/admin/improvement/health'))
    expect(router.state.matches.at(-1)?.search).toMatchObject({ days: 30 })
    expect(router.state.location.hash).toBe('helping')
  })
})

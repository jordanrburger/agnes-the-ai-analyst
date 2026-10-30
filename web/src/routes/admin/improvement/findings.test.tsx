import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { json, renderAt, stubFetch } from '../../../features/improvement/testing/harness'
import type { TopicFinding } from '../../../features/improvement/types'

stubFetch()

function finding(overrides: Partial<TopicFinding> = {}): TopicFinding {
  return {
    id: 'f1',
    node_id: 'n1',
    agent_id: null,
    agent_name: null,
    node_name: 'Chasing late invoices',
    level: 'topic',
    parent_id: 'c1',
    node_status: 'active',
    kind: 'low_success',
    status: 'open',
    window_start: '2026-09-20T07:00:00Z',
    window_end: '2026-10-20T07:00:00Z',
    metrics: { success_rate: 0.4, instance_success_rate: 0.8, behavioral_share: 0.75 },
    evidence: ['chat/t1', 'chat/t2'],
    proposal_id: null,
    detected_at: '2026-10-19T07:00:00Z',
    updated_at: '2026-10-20T07:00:00Z',
    dismissed_by: null,
    qualification: null,
    ...overrides,
  }
}

function routes(dismissed: string[]) {
  return {
    'GET /api/admin/session-analysis/taxonomy/findings': () =>
      json({
        availability: { available: true, reason: null },
        counts: {},
        findings: [
          finding({ status: dismissed.includes('f1') ? 'dismissed' : 'open' }),
          finding({ id: 'f2', node_name: 'Pipeline reviews', status: 'resolved' }),
          finding({
            id: 'f3',
            node_id: null,
            node_name: null,
            agent_id: 'a1',
            agent_name: 'Revenue helper',
            level: 'agent',
            kind: 'agent_low_success',
            qualification: {
              qualifies: false,
              rules: {
                across_topics: true,
                not_explained: false,
                many_people: true,
                editable: true,
              },
              waiting_on: ['p1'],
              instructions: 'inline',
              not_editable_reason: null,
              checked_at: '2026-10-20T07:00:00Z',
            },
          }),
        ],
      }),
    'POST /api/admin/session-analysis/taxonomy/findings/f1/dismiss': () => {
      dismissed.push('f1')
      return json(finding({ status: 'dismissed', dismissed_by: 'admin1' }))
    },
  }
}

function section(name: string): HTMLElement {
  return screen.getByRole('heading', { name }).closest('section') as HTMLElement
}

describe('/admin/improvement/findings', () => {
  it('lists open findings apart from closed ones and dismisses one', async () => {
    renderAt('/admin/improvement/findings', routes([]))
    const user = userEvent.setup()

    await screen.findByText('Chasing late invoices')
    const open = section('Needs attention')
    expect(within(open).getByText(/40% succeeded, against 80% across the instance/)).toBeTruthy()
    expect(within(section('Closed')).getByText('Pipeline reviews')).toBeTruthy()
    expect(within(open).getByText('Revenue helper')).toBeTruthy()
    expect(
      within(open).getByText(
        /Not ready for an Instruction Proposal: a knowledge or skill proposal/,
      ),
    ).toBeTruthy()

    await user.click(
      within(open).getByRole('button', {
        name: 'Actions for low success on Chasing late invoices',
      }),
    )
    await user.click(await screen.findByRole('menuitem', { name: 'Dismiss' }))
    const dialog = within(screen.getByRole('dialog', { name: 'Dismiss this finding?' }))
    await user.click(dialog.getByRole('button', { name: 'Dismiss' }))

    await waitFor(() => expect(within(section('Closed')).getByText('Dismissed')).toBeTruthy())
  })
})

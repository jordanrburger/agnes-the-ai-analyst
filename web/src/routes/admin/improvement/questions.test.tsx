import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
import { bodyOf, json, renderAt, stubFetch } from '../../../features/improvement/testing/harness'

stubFetch()

const QUESTION = {
  question_id: 'q1',
  subject: 'Do trainee hours count toward utilization?',
  status: 'open',
  reopened: false,
  signals: 3,
  distinct_users: 2,
  conversations: 3,
  first_seen_at: '2026-10-01T09:00:00Z',
  last_seen_at: '2026-10-10T09:00:00Z',
  samples: [],
  decided_by: null,
  decided_at: null,
  answer_signal_id: null,
  note: null,
  decision_id: null,
  decision_title: null,
  versions: {},
  topics: [],
  paraphrases: ['q2'],
  group_id: null,
  split: false,
  domain: null,
  suggested_merges: [],
  variants: [
    {
      question_id: 'q1',
      subject: 'Do trainee hours count toward utilization?',
      status: 'open',
      signals: 2,
      distinct_users: 1,
      conversations: 2,
      last_seen_at: '2026-10-10T09:00:00Z',
      split: false,
    },
    {
      question_id: 'q2',
      subject:
        'Should utilization count shadow and trainee rows, or only billable consultant hours?',
      status: 'open',
      signals: 1,
      distinct_users: 1,
      conversations: 1,
      last_seen_at: '2026-10-09T09:00:00Z',
      split: false,
    },
  ],
}

describe('/admin/improvement/questions', () => {
  it('answers an open question', async () => {
    renderAt('/admin/improvement/questions', {
      'GET /api/memory/open-questions': () => json({ questions: [QUESTION] }),
      'POST /api/memory/open-questions/q1/answer': () =>
        json({ ...QUESTION, status: 'answered', answer_signal_id: 'msig_1' }),
    })
    const user = userEvent.setup()
    await user.click(await screen.findByRole('button', { name: 'Answer' }))
    const dialog = within(screen.getByRole('dialog', { name: 'Answer this question' }))
    await user.type(dialog.getByLabelText('Answer'), 'No, billable hours only.')
    await user.click(dialog.getByRole('button', { name: 'Send to review' }))
    await waitFor(async () =>
      expect(await bodyOf('POST', '/api/memory/open-questions/q1/answer')).toEqual({
        answer: 'No, billable hours only.',
      }),
    )
  })
})

describe('/admin/improvement/questions grouping', () => {
  it('splits a wrongly grouped wording out of its question', async () => {
    renderAt('/admin/improvement/questions?open=q1', {
      'GET /api/memory/open-questions': () => json({ questions: [QUESTION] }),
      'PUT /api/memory/open-questions/q2/split': () =>
        json({ ...QUESTION, question_id: 'q2', variants: [QUESTION.variants[1]] }),
    })
    const user = userEvent.setup()
    expect(
      await screen.findByText(
        'Should utilization count shadow and trainee rows, or only billable consultant hours?',
      ),
    ).toBeTruthy()
    const splits = await screen.findAllByRole('button', { name: 'Split out' })
    expect(splits).toHaveLength(2)
    await user.click(splits[1] as HTMLElement)
    await waitFor(async () =>
      expect(await bodyOf('PUT', '/api/memory/open-questions/q2/split')).toBeNull(),
    )
  })
})

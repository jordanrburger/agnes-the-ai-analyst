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

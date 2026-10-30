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
  wordings: [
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

describe('/admin/improvement/questions without the transcript right', () => {
  it('reads the curated list, read-only, as an admin who may not read transcripts', async () => {
    renderAt(
      '/admin/improvement/questions',
      {
        'GET /api/memory/open-questions': () =>
          json({ detail: 'transcript_access_required' }, 403),
        'GET /api/memory/curated-questions': () => json({ questions: [QUESTION] }),
      },
      { canReadTranscripts: false },
    )
    expect(await screen.findByRole('link', { name: QUESTION.subject })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Answer' })).not.toBeInTheDocument()
  })
})

describe('/admin/improvement/questions panel', () => {
  it('links each question to its panel, headed by the question', async () => {
    renderAt('/admin/improvement/questions?view=answered', {
      'GET /api/memory/open-questions': () =>
        json({ questions: [{ ...QUESTION, status: 'answered' }] }),
    })
    const user = userEvent.setup()
    const link = await screen.findByRole('link', { name: QUESTION.subject })
    expect(link).toHaveAttribute('href', '/admin/improvement/questions?view=answered&open=q1')
    await user.click(link)
    expect(await screen.findByRole('heading', { name: QUESTION.subject })).toBeInTheDocument()
    expect(screen.getByText('2 wordings of one question')).toBeInTheDocument()
  })
})

describe('/admin/improvement/questions grouping', () => {
  it('splits a wrongly grouped wording out of its question', async () => {
    renderAt('/admin/improvement/questions?open=q1', {
      'GET /api/memory/open-questions': () => json({ questions: [QUESTION] }),
      'PUT /api/memory/open-questions/q2/split': () =>
        json({ ...QUESTION, question_id: 'q2', wordings: [QUESTION.wordings[1]] }),
    })
    const user = userEvent.setup()
    const splits = await screen.findAllByRole('button', { name: 'Split out' })
    expect(splits).toHaveLength(2)
    await user.click(splits[1] as HTMLElement)
    await waitFor(async () =>
      expect(await bodyOf('PUT', '/api/memory/open-questions/q2/split')).toBeNull(),
    )
  })
})

const PANEL_CHAT = { canChat: true }

function chatPrompt(href: string): string {
  const url = new URL(href, 'http://localhost')
  expect(url.pathname).toBe('/chat')
  return url.searchParams.get('q') ?? ''
}

describe('/admin/improvement/questions draft with Agnes', () => {
  it('opens the chat prefilled with the quoted question and a link back', async () => {
    renderAt(
      '/admin/improvement/questions?open=q1',
      { 'GET /api/memory/open-questions': () => json({ questions: [QUESTION] }) },
      PANEL_CHAT,
    )
    const link = await screen.findByRole('link', { name: 'Draft with Agnes' })
    const prompt = chatPrompt(link.getAttribute('href') ?? '')
    expect(prompt).toContain('"Do trainee hours count toward utilization?"')
    expect(prompt).toContain('questions?open=q1')
    expect(screen.getByRole('button', { name: 'Answer' })).toBeInTheDocument()
  })

  it('is hidden when the person cannot chat', async () => {
    renderAt('/admin/improvement/questions?open=q1', {
      'GET /api/memory/open-questions': () => json({ questions: [QUESTION] }),
    })
    await screen.findByRole('button', { name: 'Answer' })
    expect(screen.queryByRole('link', { name: 'Draft with Agnes' })).toBeNull()
  })

  it.each(['answered', 'dismissed', 'decided'])('is hidden on a %s question', async (status) => {
    renderAt(
      `/admin/improvement/questions?view=${status}&open=q1`,
      { 'GET /api/memory/open-questions': () => json({ questions: [{ ...QUESTION, status }] }) },
      PANEL_CHAT,
    )
    await screen.findByText('Wordings')
    expect(screen.queryByRole('link', { name: 'Draft with Agnes' })).toBeNull()
  })

  it('shows the conversations the question came from', async () => {
    const samples = [
      { source: 'chat', thread_id: 't1', conversation_end: '2026-10-01T09:00:00Z' },
      { source: 'slack', thread_id: 't2', conversation_end: null },
    ]
    renderAt('/admin/improvement/questions?open=q1', {
      'GET /api/memory/open-questions': () => json({ questions: [{ ...QUESTION, samples }] }),
    })
    expect(await screen.findByText('Where it was asked')).toBeInTheDocument()
    expect(screen.getByText('Chat conversation')).toBeInTheDocument()
    expect(screen.getByText('Slack conversation')).toBeInTheDocument()
  })

  it('leaves the section out when there are no samples', async () => {
    renderAt('/admin/improvement/questions?open=q1', {
      'GET /api/memory/open-questions': () => json({ questions: [QUESTION] }),
    })
    await screen.findByRole('button', { name: 'Answer' })
    expect(screen.queryByText('Where it was asked')).toBeNull()
  })
})

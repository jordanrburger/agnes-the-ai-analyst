import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { QuestionAsk } from '../../question-asks/api'
import { QuestionAskPanel } from './QuestionAskPanel'
import { RoutedProviders, currentApi, json, notification, stubApi } from './testSupport'

afterEach(() => vi.unstubAllGlobals())

const ITEM = notification({
  kind: 'memory_question_ask',
  title: 'Do you know? Does net revenue retention include churned accounts?',
  body: null,
  url: '/inbox?tab=needs_you',
  target_type: 'memory_question_ask',
  target_id: 'ask_1',
  needs_you: true,
})

const ASK: QuestionAsk = {
  ask_id: 'ask_1',
  question_id: 'q1',
  subject: 'Does net revenue retention include churned accounts?',
  reason: 'metric_owner',
  asked_at: '2026-11-16T08:00:00Z',
  outcome: null,
  outcome_at: null,
  distinct_users: 3,
  lookalikes: [
    { question_id: 'q2', subject: 'Is churn counted in net revenue retention?' },
    { question_id: 'q3', subject: 'Does NRR include the old plan?' },
  ],
}

function mount() {
  render(
    <RoutedProviders>
      <QuestionAskPanel
        api={currentApi()}
        item={ITEM}
        askId="ask_1"
        now={new Date('2026-11-16T10:00:00Z')}
      />
    </RoutedProviders>,
  )
}

describe('QuestionAskPanel', () => {
  it('answers with only the look-alikes ticked as the same question', async () => {
    const calls = stubApi({
      'GET /api/memory/question-asks/ask_1': () => json(ASK),
      'POST /api/memory/question-asks/ask_1/answer': () =>
        json({ ...ASK, outcome: 'answered', outcome_at: '2026-11-16T10:00:00Z' }),
    })
    const user = userEvent.setup()
    mount()
    expect(
      await screen.findByText('3 people asked this in conversations with Agnes.', { exact: false }),
    ).toBeVisible()
    await user.click(screen.getByRole('checkbox', { name: /Is churn counted/ }))
    await user.type(
      screen.getByRole('textbox', { name: 'Your answer' }),
      'Yes, churned accounts count.',
    )
    await user.click(screen.getByRole('button', { name: 'Answer' }))
    expect(await screen.findByText(/You answered this question/)).toBeVisible()
    const answer = calls.find((call) => call.path.endsWith('/answer'))
    expect(answer?.body).toEqual({
      answer: 'Yes, churned accounts count.',
      merge_question_ids: ['q2'],
    })
  })

  it('passes the question on with Not me and says so', async () => {
    stubApi({
      'GET /api/memory/question-asks/ask_1': () => json(ASK),
      'POST /api/memory/question-asks/ask_1/not-me': () =>
        json({ ...ASK, outcome: 'not_me', outcome_at: '2026-11-16T10:00:00Z' }),
    })
    const user = userEvent.setup()
    mount()
    await user.click(await screen.findByRole('button', { name: 'Not me' }))
    expect(await screen.findByText(/You passed this question on/)).toBeVisible()
  })

  it('asks before dismissing for everyone, and says plainly when someone else settled it first', async () => {
    const calls = stubApi({
      'GET /api/memory/question-asks/ask_1': () => json(ASK),
      'POST /api/memory/question-asks/ask_1/dismissal': () =>
        json({ detail: { error: 'ask_settled' } }, 409),
    })
    const user = userEvent.setup()
    mount()
    await user.click(await screen.findByRole('button', { name: 'Dismiss' }))
    expect(calls.some((call) => call.path.endsWith('/dismissal'))).toBe(false)
    const dialog = await screen.findByRole('dialog')
    expect(dialog).toHaveTextContent(/closes for everyone/)
    await user.click(screen.getByRole('button', { name: 'Dismiss for everyone' }))
    expect(await screen.findByText(/already settled/)).toBeVisible()
  })
})

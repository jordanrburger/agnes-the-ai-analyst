import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { AgentQuestionCard } from './AgentQuestionCard'
import type { ChatApi } from './api'
import type { AgentQuestion } from './model'

const open: AgentQuestion = {
  question_id: 'q_1',
  state: 'open',
  paused: false,
  answered: false,
  answered_late: false,
  for_owner: false,
}

const client = { answerQuestion: vi.fn() } as unknown as ChatApi

describe('AgentQuestionCard', () => {
  it('says why a handed-over question reached the reader', () => {
    render(
      <AgentQuestionCard
        question={{
          ...open,
          why: "You are Ondrej Sova's backup for Briefing; Ondrej Sova did not answer for 4 working hours.",
        }}
        client={client}
      />,
    )
    expect(screen.getByText(/You are Ondrej Sova's backup for Briefing/)).toBeTruthy()
    expect(screen.getByText(/Waiting for your answer/)).toBeTruthy()
  })

  it('shows no why line for a question that was not handed over', () => {
    render(<AgentQuestionCard question={open} client={client} />)
    expect(screen.queryByText(/backup for/)).toBeNull()
  })
})

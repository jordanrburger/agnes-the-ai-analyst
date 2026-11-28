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

const identity = { seed: 'agent-1', isDefault: false, name: 'Agnes' }

const client = { answerQuestion: vi.fn() } as unknown as ChatApi

const why = 'Handed over because the owner did not answer in time.'

describe('AgentQuestionCard', () => {
  it('shows the reason a handed-over question reached the reader', () => {
    render(<AgentQuestionCard question={{ ...open, why }} client={client} identity={identity} />)
    expect(screen.getByText(why)).toBeTruthy()
  })

  it('shows no reason for a question that was not handed over', () => {
    render(<AgentQuestionCard question={open} client={client} identity={identity} />)
    expect(screen.queryByText(why)).toBeNull()
  })
})

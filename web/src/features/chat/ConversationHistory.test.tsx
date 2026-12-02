import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { ConversationListItem } from '../agent-conversation/model'
import { ConversationHistory } from './ConversationHistory'

const list = vi.hoisted(() => vi.fn())
const topics = vi.hoisted(() => vi.fn())
const doneTopics = vi.hoisted(() => vi.fn())
vi.mock('../agent-conversation/api', () => ({
  conversationApi: { list, topics, doneTopics },
  DONE_TOPICS_KEY: 'agent-topics-done',
}))

const item = (over: Partial<ConversationListItem>): ConversationListItem => ({
  id: 'c1',
  title: 'Morning brief',
  started_at: '2026-10-20T08:00:00Z',
  last_message_at: null,
  message_count: 4,
  archived: false,
  live: false,
  ...over,
})

function mount(onPick = vi.fn()) {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <ConversationHistory agentId="a1" currentId="live" onPick={onPick} />
    </QueryClientProvider>,
  )
  return onPick
}

describe('ConversationHistory', () => {
  it('stays out of the way with only one conversation', async () => {
    list.mockResolvedValue({ live_session_id: 'live', items: [item({ id: 'live', live: true })] })
    mount()
    await new Promise((r) => setTimeout(r, 0))
    expect(screen.queryByRole('button', { name: 'Conversation history' })).toBeNull()
  })

  it('lists the conversations and opens the one picked', async () => {
    list.mockResolvedValue({
      live_session_id: 'live',
      items: [item({ id: 'live', live: true }), item({ id: 'old', title: 'Q3 close' })],
    })
    const onPick = mount()
    await userEvent.click(await screen.findByRole('button', { name: 'Conversation history' }))
    expect(await screen.findByRole('menuitem', { name: /Current/ })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('menuitem', { name: /Q3 close/ }))
    expect(onPick).toHaveBeenCalledWith(expect.objectContaining({ id: 'old' }))
  })
})

describe('ConversationHistory with topics', () => {
  it('lists open and done topics and opens the one picked', async () => {
    list.mockResolvedValue({ live_session_id: 'live', items: [item({ id: 'live', live: true })] })
    topics.mockResolvedValue([
      {
        session_id: 't1',
        kind: 'topic',
        title: null,
        unread: true,
        closed_at: null,
        message_count: 0,
      },
    ])
    doneTopics.mockResolvedValue([
      {
        session_id: 't2',
        kind: 'topic',
        title: 'Q3 close',
        unread: false,
        closed_at: '2026-11-01T00:00:00Z',
        message_count: 3,
      },
    ])
    const onPickTopic = vi.fn()
    render(
      <QueryClientProvider client={new QueryClient()}>
        <ConversationHistory
          agentId="a1"
          currentId="live"
          onPick={vi.fn()}
          topicsOn
          onPickTopic={onPickTopic}
        />
      </QueryClientProvider>,
    )
    await userEvent.click(await screen.findByRole('button', { name: 'Conversation history' }))
    await userEvent.click(await screen.findByRole('menuitem', { name: /New topic/ }))
    expect(onPickTopic).toHaveBeenCalledWith('t1')
    await userEvent.click(await screen.findByRole('button', { name: 'Conversation history' }))
    expect(await screen.findByRole('menuitem', { name: /Q3 close/ })).toBeInTheDocument()
    expect(screen.getByRole('menuitem', { name: 'Main conversation' })).toBeInTheDocument()
  })
})

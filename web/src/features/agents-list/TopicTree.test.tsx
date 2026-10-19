import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { TopicItem } from '../agent-conversation/model'
import { TopicTree } from './TopicTree'

const topic = (id: string, title: string, unread = false): TopicItem => ({
  session_id: id,
  kind: 'topic',
  title,
  unread,
  closed_at: null,
  message_count: 1,
})

function mount(onOpen = vi.fn(), onNew = vi.fn(), onDone = vi.fn()) {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <TopicTree
        agentId="a1"
        agentName="Cost watch"
        topics={[topic('t1', 'Q3 cost spikes', true), topic('t2', 'Vendor invoices')]}
        sessionId="t2"
        onOpen={onOpen}
        onNew={onNew}
        actions={{ onRename: vi.fn(), onDone, onReopen: vi.fn() }}
      />
    </QueryClientProvider>,
  )
  return { onOpen, onNew, onDone }
}

describe('TopicTree', () => {
  beforeEach(() => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(JSON.stringify({ data: [] }), { status: 200 })),
    )
  })

  it('lists open topics under the agent and marks the open one', () => {
    mount()
    const group = screen.getByRole('group', { name: 'Topics with Cost watch' })
    expect(group).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Vendor invoices' })).toHaveAttribute(
      'aria-current',
      'page',
    )
    expect(
      screen.getByRole('link', { name: /Q3 cost spikes/ }).closest('.list-row'),
    ).toHaveAttribute('data-strong', 'true')
  })

  it('opens a topic in place and starts a new one', async () => {
    const { onOpen, onNew } = mount()
    await userEvent.click(screen.getByRole('link', { name: /Q3 cost spikes/ }))
    expect(onOpen).toHaveBeenCalledWith('t1')
    await userEvent.click(screen.getByRole('button', { name: 'New topic' }))
    expect(onNew).toHaveBeenCalled()
  })

  it('marks a topic done from its row menu', async () => {
    const { onDone } = mount()
    await userEvent.click(screen.getByRole('button', { name: 'More actions for Vendor invoices' }))
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Mark done' }))
    expect(onDone).toHaveBeenCalledWith(expect.objectContaining({ session_id: 't2' }))
  })
})

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { TopicItem } from '../agent-conversation/model'
import { conversationApi } from '../agent-conversation/api'
import { TopicTree } from './TopicTree'
import { InRouter } from '../../test-router'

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
    <InRouter>
      <QueryClientProvider client={new QueryClient()}>
        <TopicTree
          agentId="a1"
          agentName="Cost watch"
          topics={[topic('t1', 'Q3 cost spikes', true), topic('t2', 'Vendor invoices')]}
          sessionId="t2"
          onOpen={onOpen}
          actions={{ onRename: vi.fn(), onDone, onReopen: vi.fn() }}
        />
      </QueryClientProvider>
    </InRouter>,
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

  it('opens a topic in place and offers no New topic button', async () => {
    const { onOpen } = mount()
    await userEvent.click(screen.getByRole('link', { name: /Q3 cost spikes/ }))
    expect(onOpen).toHaveBeenCalledWith('t1')
    expect(screen.queryByRole('button', { name: 'New topic' })).toBeNull()
  })

  it('draws no empty branch item under the topics when nothing is done', async () => {
    document.documentElement.dataset.look = 'next'
    try {
      mount()
      await screen.findByRole('link', { name: /Q3 cost spikes/ })
      const items = document.querySelectorAll('.agents-topics .branch-list__item')
      expect(items).toHaveLength(2)
      items.forEach((item) => expect(item.textContent?.trim()).not.toBe(''))
    } finally {
      delete document.documentElement.dataset.look
    }
  })

  it('marks a topic done from its row menu', async () => {
    const { onDone } = mount()
    await userEvent.click(screen.getByRole('button', { name: 'More actions for Vendor invoices' }))
    await userEvent.click(await screen.findByRole('menuitem', { name: 'Mark done' }))
    expect(onDone).toHaveBeenCalledWith(expect.objectContaining({ session_id: 't2' }))
  })

  it('filters a long topic list, done topics included', async () => {
    const closed = { ...topic('d1', 'Old invoice audit'), closed_at: '2026-10-01T00:00:00Z' }
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(JSON.stringify({ data: [closed] }), { status: 200 })),
    )
    render(
      <InRouter>
        <QueryClientProvider client={new QueryClient()}>
          <TopicTree
            agentId="a1"
            agentName="Cost watch"
            topics={['Q3', 'Q4', 'Payroll', 'Travel', 'Cloud', 'Legal', 'Vendor invoices'].map(
              (t, i) => topic(`t${i}`, t),
            )}
            sessionId={null}
            onOpen={vi.fn()}
            actions={{ onRename: vi.fn(), onDone: vi.fn(), onReopen: vi.fn() }}
          />
        </QueryClientProvider>
      </InRouter>,
    )
    const doneToggle = await screen.findByRole('button', { expanded: false, name: /done/i })
    await userEvent.type(screen.getByRole('searchbox'), 'AUDIT invoice')
    expect(screen.getByRole('link', { name: 'Old invoice audit' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Vendor invoices' })).not.toBeInTheDocument()
    expect(doneToggle).toHaveAttribute('aria-expanded', 'true')
    await userEvent.click(doneToggle)
    expect(screen.queryByRole('link', { name: 'Old invoice audit' })).not.toBeInTheDocument()
    expect(doneToggle).toHaveAttribute('aria-expanded', 'false')
  })

  const mountDone = (doneMode: 'shown' | 'hidden', topics: TopicItem[] = [topic('t1', 'Q3')]) => {
    const closed = { ...topic('d1', 'Old invoice audit'), closed_at: '2026-10-01T00:00:00Z' }
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(JSON.stringify({ data: [closed] }), { status: 200 })),
    )
    return render(
      <InRouter>
        <QueryClientProvider client={new QueryClient()}>
          <TopicTree
            agentId="a1"
            agentName="Cost watch"
            topics={topics}
            sessionId={null}
            onOpen={vi.fn()}
            actions={{ onRename: vi.fn(), onDone: vi.fn(), onReopen: vi.fn() }}
            doneMode={doneMode}
          />
        </QueryClientProvider>
      </InRouter>,
    )
  }

  it('lists done topics without a toggle when the Display menu shows them', async () => {
    mountDone('shown')
    expect(await screen.findByRole('link', { name: 'Old invoice audit' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /done/i })).toBeNull()
  })

  it('leaves done topics and their toggle out when the Display menu hides them', async () => {
    mountDone('hidden')
    await new Promise((r) => setTimeout(r, 50))
    expect(screen.getByRole('link', { name: 'Q3' })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Old invoice audit' })).toBeNull()
    expect(screen.queryByRole('button', { name: /done/i })).toBeNull()
  })

  it('draws nothing for an agent with only done topics while they are hidden', async () => {
    const { container } = mountDone('hidden', [])
    await new Promise((r) => setTimeout(r, 50))
    expect(container.querySelector('.agents-topics')).toBeNull()
  })

  it('reads every page of done topics', async () => {
    const pages = [
      { data: [{ ...topic('d1', 'One'), closed_at: 'x' }], has_more: true, next_cursor: 'c1' },
      { data: [{ ...topic('d2', 'Two'), closed_at: 'x' }], has_more: false, next_cursor: null },
    ]
    const fetchMock = vi.fn(
      async (_url: string) => new Response(JSON.stringify(pages.shift()), { status: 200 }),
    )
    vi.stubGlobal('fetch', fetchMock)
    const done = await conversationApi.doneTopics('a1')
    expect(done.map((t) => t.session_id)).toEqual(['d1', 'd2'])
    expect(fetchMock.mock.calls[1]?.[0]).toContain('cursor=c1')
  })
})

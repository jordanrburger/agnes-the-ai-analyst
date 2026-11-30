import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from '../../api/client'
import type { ScheduleRow } from '../agent-schedules/types'
import type { AgentIndexRow } from '../agents-list/model'
import { AgentProblemsNote } from './AgentProblemsNote'
import { AgentConversationHostContext, type AgentConversationHost } from './host'

beforeEach(() => {
  vi.stubGlobal(
    'fetch',
    async () =>
      new Response('{}', { status: 500, headers: { 'Content-Type': 'application/json' } }),
  )
})
afterEach(() => vi.unstubAllGlobals())

const agent = (over: Partial<AgentIndexRow> = {}) =>
  ({
    id: 'a1',
    slug: 'close-checker',
    name: 'Close checker',
    status: 'ready',
    is_default: false,
    mine: true,
    editable: true,
    ownership: { kind: 'mine', owner_name: null },
    ...over,
  }) as unknown as AgentIndexRow

const asked = {
  id: 's1',
  agent_id: 'a1',
  name: 'Monday digest',
  attention_count: 1,
  attention_run_ids: ['r1'],
  connection_issues: [],
  last_run: { id: 'r1', status: 'needs_input' },
  attention_summary: {
    all_failed: false,
    count: 1,
    last_at: '2026-10-09T08:00:00Z',
    last_status: 'needs_input',
    last_message: 'Which region?',
    fix: { kind: 'conversation', label: 'Answer', href: '/chat?session=old-1' },
  },
} as unknown as ScheduleRow

function mount(a: AgentIndexRow, schedules: ScheduleRow[]) {
  const onMarkHandled = vi.fn()
  const host = {
    agent: a,
    schedules,
    onMarkHandled,
    onSchedulesChanged: vi.fn(),
  } as unknown as AgentConversationHost
  render(
    <QueryClientProvider client={new QueryClient()}>
      <AgentConversationHostContext.Provider value={host}>
        <AgentProblemsNote api={createApiClient('csrf-test', 'http://localhost')} admin={false} />
      </AgentConversationHostContext.Provider>
    </QueryClientProvider>,
  )
  return { onMarkHandled }
}

describe('AgentProblemsNote', () => {
  it('shows what the agent asks with its fix and lets the owner mark it handled', async () => {
    const { onMarkHandled } = mount(agent(), [asked])
    expect(screen.getByText(/asked: “Which region\?”/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Answer' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /Mark “Monday digest” as handled/ }))
    expect(onMarkHandled).toHaveBeenCalledWith(asked)
  })

  it('shows nothing to a person the agent is shared with', () => {
    mount(agent({ mine: false, editable: false, ownership: { kind: 'shared' } } as never), [asked])
    expect(screen.queryByText(/asked:/)).toBeNull()
  })
})

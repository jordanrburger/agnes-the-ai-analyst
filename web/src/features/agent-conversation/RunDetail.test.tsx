import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import type { ScheduleRow } from '../agent-schedules/types'
import type { AgentRun, AgentsListApi } from '../agents-list/api'
import userEvent from '@testing-library/user-event'
import { AsideWidthContext } from '../../patterns/AsideWidth'
import { RunDetail } from './RunDetail'

vi.mock('../agents-list/Transcript', () => ({ Transcript: () => null }))
vi.mock('./api', () => ({ conversationApi: { run: async () => ({}) } }))

const SCHEDULE = {
  id: 's1',
  name: 'Weekly pipeline digest',
  connection_issues: [],
} as unknown as ScheduleRow

const failed = (over: Partial<AgentRun>) =>
  ({
    id: 'r1',
    status: 'failed',
    trigger_kind: 'manual',
    content_withheld: false,
    started_at: '2026-10-17T08:00:00Z',
    duration_ms: 1000,
    error_message: 'boom',
    error_code: null,
    fix: null,
    ...over,
  }) as unknown as AgentRun

function mount(run: AgentRun) {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <RunDetail
        run={run}
        schedule={SCHEDULE}
        owner="Dana"
        slug="pipeline-digest"
        client={{} as AgentsListApi}
        onBack={vi.fn()}
        onRunAgain={vi.fn()}
      />
    </QueryClientProvider>,
  )
}

describe('RunDetail · a failed run', () => {
  it('offers the known fix and no Run again when the budget ran out', () => {
    const href = '/agents?open=a1&section=execution'
    mount(
      failed({
        error_code: 'run_budget_exhausted',
        error_message: 'run_budget_exhausted',
        fix: { kind: 'section', label: 'Raise the run budget', href },
      }),
    )
    expect(screen.getByRole('link', { name: 'Raise the run budget' })).toHaveAttribute('href', href)
    expect(screen.queryByRole('button', { name: 'Run again' })).toBeNull()
  })

  it('offers Run again when trying again can help', () => {
    mount(failed({ fix: { kind: 'retry', label: 'Try again', href: null } }))
    expect(screen.getByRole('button', { name: 'Run again' })).toBeInTheDocument()
  })
})

describe('RunDetail · panel width', () => {
  it('toggles the panel between normal and wide', async () => {
    const toggle = vi.fn()
    render(
      <AsideWidthContext.Provider value={{ wide: false, toggle, collapse: vi.fn() }}>
        <QueryClientProvider client={new QueryClient()}>
          <RunDetail
            run={failed({})}
            schedule={SCHEDULE}
            owner="Dana"
            slug="pipeline-digest"
            client={{} as AgentsListApi}
            onBack={vi.fn()}
            onRunAgain={vi.fn()}
          />
        </QueryClientProvider>
      </AsideWidthContext.Provider>,
    )
    await userEvent.click(screen.getByRole('button', { name: 'Expand panel' }))
    expect(toggle).toHaveBeenCalledOnce()
  })

  it('gives the width back when the run view closes', () => {
    const collapse = vi.fn()
    const { unmount } = render(
      <AsideWidthContext.Provider value={{ wide: true, toggle: vi.fn(), collapse }}>
        <QueryClientProvider client={new QueryClient()}>
          <RunDetail
            run={failed({})}
            schedule={SCHEDULE}
            owner="Dana"
            slug="pipeline-digest"
            client={{} as AgentsListApi}
            onBack={vi.fn()}
            onRunAgain={vi.fn()}
          />
        </QueryClientProvider>
      </AsideWidthContext.Provider>,
    )
    expect(collapse).not.toHaveBeenCalled()
    unmount()
    expect(collapse).toHaveBeenCalledOnce()
  })

  it('has no expand control outside a resizable panel', () => {
    mount(failed({}))
    expect(screen.queryByRole('button', { name: 'Expand panel' })).toBeNull()
  })
})

describe('RunDetail · facts beside the chat', () => {
  it('leaves the report to the chat and keeps the transcript folded', () => {
    render(
      <QueryClientProvider client={new QueryClient()}>
        <RunDetail
          run={failed({})}
          schedule={SCHEDULE}
          owner="Dana"
          slug="pipeline-digest"
          client={{} as AgentsListApi}
          onBack={vi.fn()}
          onRunAgain={vi.fn()}
          facts
        />
      </QueryClientProvider>,
    )
    expect(screen.queryByRole('button', { name: /Runs/ })).toBeNull()
    expect(screen.queryByRole('heading', { name: 'Transcript' })).toBeNull()
    expect(screen.getByRole('button', { name: 'Show transcript' })).toHaveAttribute(
      'aria-expanded',
      'false',
    )
    expect(screen.queryByRole('heading', { level: 3 })).toBeNull()
  })
})

describe('RunDetail · Continue in chat', () => {
  const done = (over: Partial<AgentRun>) =>
    failed({ status: 'completed', error_message: null, session_id: 'sess 1', ...over })

  it('links a finished run to its conversation', () => {
    mount(done({}))
    expect(screen.getByRole('link', { name: 'Continue in chat' })).toHaveAttribute(
      'href',
      '/chat?session=sess%201',
    )
  })

  it('offers it beside the facts too', () => {
    render(
      <QueryClientProvider client={new QueryClient()}>
        <RunDetail
          run={done({})}
          schedule={SCHEDULE}
          owner="Dana"
          slug="pipeline-digest"
          client={{} as AgentsListApi}
          onBack={vi.fn()}
          onRunAgain={vi.fn()}
          facts
        />
      </QueryClientProvider>,
    )
    expect(screen.getByRole('link', { name: 'Continue in chat' })).toHaveAttribute(
      'href',
      '/chat?session=sess%201',
    )
  })

  it('is absent when the run kept no conversation', () => {
    mount(done({ session_id: null }))
    expect(screen.queryByRole('link', { name: 'Continue in chat' })).toBeNull()
  })

  it('is absent when the conversation is private to whoever ran it', () => {
    mount(done({ content_withheld: true }))
    expect(screen.queryByRole('link', { name: 'Continue in chat' })).toBeNull()
  })
})

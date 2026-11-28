import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { AgentSchedulesApi } from '../agent-schedules/api'
import type { ScheduleRow } from '../agent-schedules/types'
import type { AgentsListApi } from '../agents-list/api'
import type { AgentIndexRow } from '../agents-list/model'
import { AgentPanel } from './AgentPanel'
import { InRouter } from '../../test-router'

const AGENT = {
  id: 'a1',
  name: 'Close checker',
  slug: 'close-checker',
  status: 'ready',
  mine: true,
  editable: true,
  deletable: true,
  attention: 0,
  asking: 0,
  running: false,
  failed: false,
  stuck: false,
  is_default: false,
  role: 'Checks the month-end close',
  counts: { schedules: 1, knowledge: 0, tools: 0 },
  ownership: { kind: 'mine', owner_name: null, owner_active: true, via_groups: [] },
  ingredients: [],
  sharing: null,
} as unknown as AgentIndexRow

const SCHEDULE = {
  id: 's1',
  name: 'Morning check',
  schedule: '0 8 * * *',
  schedule_label: 'Every day at 8:00',
  enabled: true,
  next_run_at: null,
  last_run: null,
  run_count: 4,
  connection_issues: [],
} as unknown as ScheduleRow

const run = (id: string, status: string, error = '') => ({
  id,
  status,
  error_message: error,
  error_code: null,
  started_at: '2026-10-10T08:00:00Z',
  summary: status === 'succeeded' ? 'All balanced' : null,
  trigger_ref: 's1',
})

const RUNS = [
  run('r1', 'failed', 'boom'),
  run('r2', 'failed', 'boom'),
  run('r3', 'succeeded'),
  run('r4', 'succeeded'),
  run('r5', 'succeeded'),
]

const WEEKLY = { ...SCHEDULE, id: 's2', name: 'Weekly digest' } as ScheduleRow

const mixed = [
  { ...run('m1', 'succeeded'), trigger_ref: 's1', summary: 'Morning ok' },
  { ...run('m2', 'succeeded'), trigger_ref: 's2', summary: 'Digest sent' },
]

const RECEIVED = {
  ...AGENT,
  mine: false,
  editable: false,
  ownership: {
    kind: 'shared',
    owner_name: 'Finn Okafor',
    owner_active: true,
    via_groups: ['Finance'],
    via_everyone: false,
  },
} as unknown as AgentIndexRow

type Routes = Record<string, unknown>

function stubFetch(routes: Routes) {
  const seen: string[] = []
  vi.stubGlobal('fetch', async (input: RequestInfo | URL) => {
    const url = new URL(String(input), 'http://localhost')
    const key = `${url.pathname}${url.search}`
    seen.push(key)
    const body = routes[key] ?? routes[url.pathname]
    if (body === undefined) return new Response('{}', { status: 404 })
    if (body instanceof Response) return body
    return new Response(JSON.stringify(body), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    })
  })
  return seen
}

afterEach(() => vi.unstubAllGlobals())

function mount(extra: Partial<Parameters<typeof AgentPanel>[0]> = {}, runs = RUNS) {
  const client = {
    runs: vi.fn(async () => ({ data: runs, has_more: false, next_cursor: null })),
    run: vi.fn(async (_slug: string, id: string) => runs.find((r) => r.id === id)),
    reach: vi.fn(async () => ({ agent_id: 'a1', areas: [] })),
  } as unknown as AgentsListApi
  const onSelectRun = vi.fn()
  render(
    <InRouter>
      <QueryClientProvider client={new QueryClient()}>
        <AgentPanel
          agent={AGENT}
          brand="Agnes"
          schedules={[SCHEDULE]}
          schedulesLoading={false}
          client={client}
          runStopping={{ enabled: false, offText: '' }}
          scheduleClient={{ runNow: vi.fn() } as unknown as AgentSchedulesApi}
          onSchedulesChanged={() => undefined}
          onClose={() => undefined}
          onSelectRun={onSelectRun}
          onDetailRun={() => undefined}
          {...extra}
        />
      </QueryClientProvider>
    </InRouter>,
  )
  return { onSelectRun, client }
}

describe('AgentPanel', () => {
  it('switches segments', async () => {
    mount()
    expect(await screen.findByRole('button', { name: 'Schedule actions' })).toBeInTheDocument()
    await userEvent.click(screen.getByRole('radio', { name: /^About/ }))
    expect(screen.queryByRole('button', { name: 'Schedule actions' })).toBeNull()
    expect(await screen.findByText('Checks the month-end close')).toBeInTheDocument()
  })

  it('folds identical consecutive failures into one row', async () => {
    mount()
    expect(await screen.findByText(/Failed 2 times in a row/)).toBeInTheDocument()
    expect(screen.getAllByRole('option')).toHaveLength(3)
  })

  it('selects a run on click and marks the selected one', async () => {
    const { onSelectRun } = mount({ selectedRunId: 'r4' })
    const rows = await screen.findAllByRole('option')
    expect(rows.find((r) => r.dataset.activityId === 'r4')).toHaveAttribute('aria-selected', 'true')
    await userEvent.click(rows[0]!)
    expect(onSelectRun).toHaveBeenCalledWith(expect.objectContaining({ id: 'r3' }))
  })

  it('moves focus with the arrow keys and only shows a run on Enter', async () => {
    const { onSelectRun } = mount()
    const rows = await screen.findAllByRole('option')
    rows[0]!.focus()
    await userEvent.keyboard('{ArrowDown}')
    expect(rows[1]).toHaveFocus()
    expect(onSelectRun).not.toHaveBeenCalled()
    await userEvent.keyboard('{Enter}')
    expect(onSelectRun).toHaveBeenCalledTimes(1)
  })

  it('shows the latest five runs and the rest on Show all runs', async () => {
    const many = Array.from({ length: 12 }, (_, i) => ({
      ...run(`n${i}`, 'succeeded'),
      started_at: `2026-10-${String(20 - i).padStart(2, '0')}T08:00:00Z`,
      summary: `Run ${i}`,
    }))
    mount({}, many)
    expect(await screen.findAllByRole('option')).toHaveLength(5)
    expect(screen.queryByRole('searchbox', { name: 'Search runs' })).toBeNull()
    await userEvent.click(screen.getByRole('button', { name: 'Show all runs' }))
    expect(screen.getAllByRole('option')).toHaveLength(12)
    expect(screen.queryByRole('button', { name: 'Show all runs' })).toBeNull()
    expect(screen.getByRole('searchbox', { name: 'Search runs' })).toBeInTheDocument()
  })

  it('opens the full list when the selected run is older than the latest five', async () => {
    const many = Array.from({ length: 8 }, (_, i) => ({
      ...run(`n${i}`, 'succeeded'),
      started_at: `2026-10-${String(20 - i).padStart(2, '0')}T08:00:00Z`,
    }))
    mount({ selectedRunId: 'n7' }, many)
    await waitFor(() => expect(screen.getAllByRole('option')).toHaveLength(8))
  })

  it('has no Show all runs or search when every run already fits', async () => {
    mount()
    await screen.findAllByRole('option')
    expect(screen.queryByRole('button', { name: 'Show all runs' })).toBeNull()
    expect(screen.queryByRole('searchbox', { name: 'Search runs' })).toBeNull()
  })

  it('filters the full list by what the run found and searches headlines', async () => {
    const many = Array.from({ length: 12 }, (_, i) =>
      i < 2
        ? run(`f${i}`, 'failed', 'boom')
        : { ...run(`n${i}`, 'succeeded'), summary: 'All balanced' },
    )
    mount({}, many)
    await userEvent.click(await screen.findByRole('button', { name: 'Show all runs' }))
    await userEvent.click(screen.getByRole('button', { name: 'Filter' }))
    await userEvent.click(await screen.findByRole('checkbox', { name: /Failed/ }))
    expect(screen.queryByText('All balanced')).toBeNull()
    await userEvent.clear(screen.getByRole('searchbox', { name: 'Search runs' }))
    await userEvent.type(screen.getByRole('searchbox', { name: 'Search runs' }), 'zzz')
    expect(await screen.findByText('No runs match.')).toBeInTheDocument()
  })

  it('puts Run now first in a schedule’s menu', async () => {
    const runNow = vi.fn(async () => ({}))
    mount({ scheduleClient: { runNow } as unknown as AgentSchedulesApi })
    await userEvent.click(await screen.findByRole('button', { name: 'Schedule actions' }))
    const items = await screen.findAllByRole('menuitem')
    expect(items.map((i) => i.textContent)).toEqual(['Run now', 'Edit…', 'Pause', 'Delete…'])
    await userEvent.click(items[0]!)
    expect(runNow).toHaveBeenCalledWith('close-checker', 's1')
  })

  it('counts a schedule’s failures in a row and opens the run for the reason', async () => {
    const onDetailRun = vi.fn()
    const failing = {
      ...SCHEDULE,
      last_run: { id: 'r1', status: 'failed', started_at: '2026-10-10T08:00:00Z' },
    } as unknown as ScheduleRow
    mount({ schedules: [failing], onDetailRun })
    expect(await screen.findByText(/Failed 2 times$/)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'See why' }))
    expect(onDetailRun).toHaveBeenCalledWith('r1')
  })

  it('answers a schedule that needs you in the conversation', async () => {
    const asking = {
      ...SCHEDULE,
      last_run: { id: 'q1', status: 'needs_input', started_at: '2026-10-10T08:00:00Z' },
    } as unknown as ScheduleRow
    const { onSelectRun } = mount({ schedules: [asking] })
    await userEvent.click(await screen.findByRole('button', { name: 'Answer' }))
    expect(onSelectRun).toHaveBeenCalledWith({ id: 'q1' })
  })

  it('names the schedule under a run when there are several', async () => {
    mount({ schedules: [SCHEDULE, WEEKLY] }, mixed)
    const rows = await screen.findAllByRole('option')
    const digest = rows.find((r) => r.dataset.activityId === 'm2')!
    expect(within(digest).getByText('Weekly digest')).toBeInTheDocument()
  })

  it('names the schedule in rows only when there are several', async () => {
    mount({ schedules: [SCHEDULE] }, mixed)
    await screen.findAllByRole('option')
    expect(screen.queryByRole('button', { name: /Morning check/ })).toBeNull()
    expect(within(screen.getAllByRole('option')[0]!).queryByText('Morning check')).toBeNull()
  })
})

describe('AgentPanel · tabs', () => {
  it('names its tabs Runs, Files and About', async () => {
    mount()
    const tabs = await screen.findByRole('radiogroup')
    expect(
      within(tabs)
        .getAllByRole('radio')
        .map((r) => r.textContent),
    ).toEqual(['Runs', 'Files', 'About'])
    expect(screen.queryByRole('heading', { name: 'Close checker' })).toBeNull()
  })

  it('opens a recipient with no runs of their own on About', async () => {
    mount({ agent: RECEIVED }, [])
    await waitFor(() => expect(screen.getByRole('radio', { name: /^About/ })).toBeChecked())
    expect(screen.getByRole('definition', { name: 'Sharing' })).toBeInTheDocument()
  })

  it('opens a recipient on Runs with their own runs and the owner line', async () => {
    const { client } = mount({ agent: RECEIVED }, [
      { ...run('c1', 'succeeded'), trigger_ref: 'chat', summary: 'Your answer' },
    ])
    expect(await screen.findByText('Your answer')).toBeInTheDocument()
    expect(screen.getByRole('radio', { name: /^Runs/ })).toBeChecked()
    expect(
      screen.getByText(
        'Finn Okafor’s schedule runs for Finn only. Duplicate it to schedule your own.',
      ),
    ).toBeInTheDocument()
    expect(client.runs).toHaveBeenCalledWith('close-checker', undefined, {
      limit: 25,
      mine: true,
    })
  })

  it('offers a recipient their own copy to put on a schedule', async () => {
    const onDuplicate = vi.fn()
    mount(
      {
        agent: { ...RECEIVED, counts: { schedules: 0, knowledge: 0, tools: 0 } } as AgentIndexRow,
        onDuplicate,
      },
      [{ ...run('c1', 'succeeded'), trigger_ref: 'chat', summary: 'Your answer' }],
    )
    expect(
      await screen.findByText('It runs when you ask. Duplicate it to put it on a schedule.'),
    ).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: 'Duplicate' }))
    expect(onDuplicate).toHaveBeenCalledTimes(1)
  })

  it('keeps only the tabs and Close in the top row, with Edit agent at the end of About', async () => {
    mount()
    await screen.findByRole('button', { name: 'Schedule actions' })
    expect(screen.queryByRole('link', { name: 'Edit agent' })).toBeNull()
    expect(screen.queryByRole('img', { name: 'Needs your attention' })).toBeNull()
    await userEvent.click(screen.getByRole('radio', { name: /^About/ }))
    expect(await screen.findByRole('link', { name: 'Edit agent' })).toHaveAttribute(
      'href',
      '/agents/build?open=a1',
    )
  })

  it('goes from About to the schedules on Manage', async () => {
    mount()
    await userEvent.click(await screen.findByRole('radio', { name: /^About/ }))
    await userEvent.click(await screen.findByRole('button', { name: 'Manage' }))
    expect(screen.getByRole('radio', { name: /^Runs/ })).toBeChecked()
  })

  it('has no Edit agent for a recipient', async () => {
    mount({ agent: RECEIVED }, [])
    await waitFor(() => expect(screen.getByRole('radio', { name: /^About/ })).toBeChecked())
    expect(screen.queryByRole('link', { name: 'Edit agent' })).toBeNull()
  })
})

describe('AgentPanel · Files', () => {
  const FILES = {
    files: [
      {
        path: 'outputs/old.csv',
        name: 'old.csv',
        size_bytes: 10,
        modified_at: '2026-10-10T08:00:00Z',
      },
      {
        path: 'uploads/brief.pdf',
        name: 'brief.pdf',
        size_bytes: 10,
        modified_at: '2026-10-12T08:00:00Z',
      },
      {
        path: 'outputs/helper.py',
        name: 'helper.py',
        size_bytes: 10,
        modified_at: '2026-10-13T08:00:00Z',
      },
      {
        path: '.claude/notes.md',
        name: 'notes.md',
        size_bytes: 10,
        modified_at: '2026-10-14T08:00:00Z',
      },
    ],
    truncated: false,
  }
  const RUN_FILES = {
    items: [
      {
        run_id: 'r9',
        schedule_id: 'morning-check',
        schedule_name: 'Morning check',
        finished_at: '2026-10-11T08:05:00Z',
        files: [
          {
            name: 'digest.md',
            url: '/api/chat/sessions/run-9/files/download?path=outputs%2Fdigest.md',
            kind: 'document',
          },
        ],
      },
      { run_id: 'r8', finished_at: '2026-10-10T08:05:00Z', files: [] },
    ],
    live: true,
  }

  const expectNoFiles = () => {
    expect(screen.queryByRole('link')).not.toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  }

  const openFiles = async () => {
    await userEvent.click(await screen.findByRole('radio', { name: /^Files/ }))
  }

  it('lists what this conversation holds, newest first, and the files its runs made', async () => {
    stubFetch({
      '/api/chat/sessions/s-live/files': FILES,
      '/api/chat/agents/a1/runs?session_id=s-live': RUN_FILES,
    })
    mount({ sessionId: 's-live' })
    await openFiles()
    const mine = await screen.findByRole('region', { name: 'This conversation' })
    const links = within(mine).getAllByRole('link')
    expect(links.map((l) => l.textContent)).toEqual(['brief.pdf', 'old.csv'])
    expect(links[0]).toHaveAttribute(
      'href',
      '/api/chat/sessions/s-live/files/download?path=uploads%2Fbrief.pdf',
    )
    expect(links[0]).toHaveAttribute('download')
    const runs = screen.getByRole('region', { name: 'From runs' })
    expect(within(runs).getByText(/Scheduled run · Morning check/)).toBeInTheDocument()
    expect(within(runs).getByRole('link', { name: /digest\.md/ })).toHaveAttribute('download')
    expect(within(runs).getAllByRole('link')).toHaveLength(1)
  })

  it('finds the live conversation when the page has not reported one', async () => {
    const seen = stubFetch({
      '/api/chat/agents/a1/conversations': { live_session_id: 's-found', items: [] },
      '/api/chat/sessions/s-found/files': FILES,
      '/api/chat/agents/a1/runs?session_id=s-found': { items: [], live: true },
    })
    mount()
    await openFiles()
    expect(await screen.findByRole('link', { name: /brief\.pdf/ })).toBeInTheDocument()
    expect(seen).toContain('/api/chat/sessions/s-found/files')
  })

  it('never asks for Agnes’s conversations, and shows no error before her first one', async () => {
    const seen = stubFetch({})
    mount({ agent: { ...AGENT, is_default: true } })
    await openFiles()
    expectNoFiles()
    expect(seen).toEqual([])
  })

  it('lists the chat artifacts first and hands file actions to the chat', async () => {
    stubFetch({
      '/api/chat/sessions/s-live/files': FILES,
      '/api/chat/agents/a1/runs?session_id=s-live': { items: [], live: true },
    })
    const act = vi.fn()
    mount({
      sessionId: 's-live',
      conversation: {
        sessionId: 's-live',
        beside: true,
        act,
        saves: [
          {
            path: 'uploads/brief.pdf',
            stamp: 'size:10@2026-10-12T08:00:00Z',
            state: { status: 'saved', url: '/library/x' },
          },
        ],
        artifacts: [
          {
            artifact_id: 'art-1',
            share_id: null,
            title: 'Weekly KPI snapshot',
            url: 'http://hub.localhost/p/art-1',
            roles: ['read'],
          } as never,
        ],
      },
    })
    await openFiles()
    const artifacts = screen.getByRole('region', { name: 'Artifacts' })
    expect(within(artifacts).getByText('Weekly KPI snapshot')).toBeInTheDocument()
    const mine = await screen.findByRole('region', { name: 'This conversation' })
    expect(within(mine).getByText('Saved to Library')).toBeInTheDocument()
    await userEvent.click(within(mine).getByText('brief.pdf'))
    expect(act).toHaveBeenCalledWith({
      action: 'preview',
      file: expect.objectContaining({ path: 'uploads/brief.pdf' }),
    })
  })

  it('says there are no files yet', async () => {
    stubFetch({
      '/api/chat/sessions/s-live/files': { files: [], truncated: false },
      '/api/chat/agents/a1/runs?session_id=s-live': { items: [], live: true },
    })
    mount({ sessionId: 's-live' })
    await openFiles()
    expect(await screen.findByText(/^No files yet\./)).toBeInTheDocument()
    expect(screen.queryByText('Loading files…')).not.toBeInTheDocument()
    expectNoFiles()
  })

  it('offers Retry when the files could not be loaded', async () => {
    let fail = true
    vi.stubGlobal('fetch', async (input: RequestInfo | URL) => {
      const url = new URL(String(input), 'http://localhost')
      if (url.pathname === '/api/chat/sessions/s-live/files') {
        if (fail) return new Response('{}', { status: 502 })
        return new Response(JSON.stringify(FILES), { status: 200 })
      }
      return new Response(JSON.stringify({ items: [], live: true }), { status: 200 })
    })
    mount({ sessionId: 's-live' })
    await openFiles()
    expect(
      await screen.findByText('Files from this conversation could not be loaded.'),
    ).toBeInTheDocument()
    fail = false
    await userEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(await screen.findByRole('link', { name: /brief\.pdf/ })).toBeInTheDocument()
  })

  it('shows a recipient only their own conversation files, never the runs', async () => {
    const seen = stubFetch({
      '/api/chat/sessions/s-live/files': FILES,
      '/api/chat/agents/a1/runs?session_id=s-live': RUN_FILES,
    })
    mount({ agent: RECEIVED, sessionId: 's-live' }, [])
    await openFiles()
    expect(await screen.findByRole('region', { name: 'This conversation' })).toBeInTheDocument()
    expect(screen.queryByRole('region', { name: 'From runs' })).toBeNull()
    expect(seen.some((u) => u.startsWith('/api/chat/agents/a1/runs'))).toBe(false)
  })
})

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { DayBrief, DayFeed, IssueDetail, homeDashboardApi } from './api'
import { DayPanelProvider } from './DayPanelProvider'
import { TasksCard, TodayCard } from './YourDay'
import { withFeed, type DayGroup } from './dayModel'

type Client = ReturnType<typeof homeDashboardApi>

const now = new Date('2026-11-02T10:00:00+01:00')
const daysBefore = (days: number) =>
  new Date(now.getFullYear(), now.getMonth(), now.getDate() - days, now.getHours())
const inMinutes = (m: number) => new Date(now.getTime() + m * 60_000).toISOString()

const group = (kind: 'meeting' | 'task', items: DayFeed['items']): DayGroup =>
  withFeed(
    {
      kind,
      source: { id: kind, name: kind === 'meeting' ? 'Google Calendar' : 'Linear' },
      state: 'ready',
      items: [],
    },
    { state: 'ready', items },
  )

const row = (over: Partial<DayFeed['items'][number]>): DayFeed['items'][number] => ({
  id: 'x',
  title: 'x',
  all_day: false,
  attendees: [],
  labels: [],
  ...over,
})

const READY: DayBrief = {
  state: 'ready',
  nothing_new: false,
  compared: true,
  prepared_at: now.toISOString(),
  bullets: [{ text: 'Petr owes the Q4 numbers from last week.', sources: ['previous'] }],
  sources: [{ id: 'previous', kind: 'previous', label: 'Last time, Oct 16', url: null }],
  message: null,
}

const DETAIL: IssueDetail = {
  state: 'ready',
  description: '**Problem.** Admins can’t see who uses an agent.',
  status_since: daysBefore(21).toISOString(),
  parent: {
    key: 'TEAG-292',
    title: null,
    status: null,
    url: 'https://linear.app/k/issue/TEAG-292',
  },
  blocked_by: [{ key: 'TEAG-300', title: 'Grant API', status: 'Todo', url: null }],
  links: [{ title: 'Show waiting shares', url: 'https://github.com/keboola/agnes/pull/3886' }],
  comments: [
    { author: 'Petr', body: 'Also show the count on Access.', created_at: now.toISOString() },
  ],
  comment_count: 4,
  more_comments: false,
}

function setup(brief: DayBrief, detail: IssueDetail = DETAIL) {
  const client = {
    brief: vi.fn().mockResolvedValue(brief),
    issue: vi.fn().mockResolvedValue(detail),
    pins: vi.fn().mockResolvedValue({ pins: [] }),
  } as unknown as Client
  const meetings = group('meeting', [
    row({
      id: 'sync',
      title: 'Agnes Sync',
      start: inMinutes(20),
      end: inMinutes(80),
      attendees: ['Petr', 'Ana'],
      description: 'Q4 numbers',
    }),
  ])
  const tasks = group('task', [
    row({ id: 'TEAG-1', title: 'Ship it', context: 'TEAG-1', status: 'in_progress' }),
  ])
  render(
    <QueryClientProvider client={new QueryClient()}>
      <DayPanelProvider client={client}>
        <TodayCard runs={[]} now={now} groups={[meetings]} />
        <TasksCard now={now} group={tasks} />
      </DayPanelProvider>
    </QueryClientProvider>,
  )
  return client
}

describe('the day panel', () => {
  beforeEach(() => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(now)
  })
  afterEach(() => vi.useRealTimers())

  it('opens on a row and prepares a brief only when asked', async () => {
    const client = setup(READY)
    const opener = screen
      .getAllByRole('button', { name: /Agnes Sync/ })
      .find((button) => button.getAttribute('aria-haspopup') === 'dialog')
    fireEvent.click(opener!)
    expect(await screen.findByRole('dialog')).toBeTruthy()
    expect(await screen.findByText('Petr, Ana')).toBeTruthy()
    expect(client.brief).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Prepare a brief' }))
    expect(await screen.findByText('Petr owes the Q4 numbers from last week.')).toBeTruthy()
    expect(screen.getByText('Last time, Oct 16')).toBeTruthy()
    expect(client.brief).toHaveBeenCalledWith(
      expect.objectContaining({ kind: 'meeting', id: 'sync', fresh: false }),
    )
  })

  it('starts the brief straight away from Prepare', async () => {
    const client = setup({ ...READY, bullets: [], sources: [], nothing_new: true, compared: false })
    fireEvent.click(screen.getByRole('button', { name: 'Prepare for Agnes Sync' }))
    expect(await screen.findByText(/Nothing beyond what’s above/)).toBeTruthy()
    await waitFor(() => expect(client.brief).toHaveBeenCalledTimes(1))
  })

  it('opens an issue with its own actions', async () => {
    setup(READY)
    fireEvent.click(screen.getByRole('button', { name: /^(?!Help me).*Ship it/ }))
    expect(await screen.findByRole('button', { name: 'Help me' })).toBeTruthy()
  })

  it('shows where an issue stands, what blocks it and the latest from Linear', async () => {
    const client = setup(READY)
    fireEvent.click(screen.getByRole('button', { name: /^(?!Help me).*Ship it/ }))
    expect(await screen.findByText(/for 21 days/)).toBeTruthy()
    expect(screen.getByText('TEAG-300 Grant API')).toBeTruthy()
    expect(screen.getByText('Show waiting shares')).toBeTruthy()
    expect(screen.getByText('Pull request · agnes #3886')).toBeTruthy()
    expect(screen.getByText('Also show the count on Access.')).toBeTruthy()
    expect(screen.getByText('3 older in Linear')).toBeTruthy()
    expect(client.issue).toHaveBeenCalledWith('TEAG-1')
  })

  it('keeps the panel useful when Linear can’t be read in depth', async () => {
    setup(READY, { ...DETAIL, state: 'error' })
    fireEvent.click(screen.getByRole('button', { name: /^(?!Help me).*Ship it/ }))
    expect(await screen.findByText(/couldn’t be read from Linear/)).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Help me' })).toBeTruthy()
  })
})

import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { ASK_HANDOFF_KEY } from '../../patterns/askHandoff'
import { TasksCard, TodayCard } from './YourDay'
import { withFeed, type DayGroup } from './dayModel'
import type { DayFeed } from './api'

const connected = (kind: 'meeting' | 'task'): DayGroup => ({
  kind,
  source: { id: kind, name: kind === 'meeting' ? 'Google Calendar' : 'Linear' },
  state: 'ready',
  items: [],
})

type Row = Omit<DayFeed['items'][number], 'all_day' | 'attendees' | 'labels'> &
  Partial<Pick<DayFeed['items'][number], 'all_day' | 'attendees' | 'labels'>>

const feed = (items: Row[]): DayFeed => ({
  state: 'ready',
  items: items.map((row) => ({ all_day: false, attendees: [], labels: [], ...row })),
})

const now = new Date('2026-10-23T08:00:00+02:00')

describe('a connected calendar and Linear', () => {
  it('lists today’s meetings and open issues, opening each in its own tool', () => {
    render(
      <>
        <TodayCard
          runs={[]}
          now={now}
          groups={[
            withFeed(
              connected('meeting'),
              feed([
                {
                  id: 'e1',
                  title: 'Agnes Sync',
                  start: '2026-10-23T09:30:00+02:00',
                  end: '2026-10-23T10:30:00+02:00',
                  url: 'https://calendar.example.com/e1',
                  context: 'Petr, 12 people',
                },
              ]),
            ),
          ]}
        />
        <TasksCard
          now={now}
          group={withFeed(
            connected('task'),
            feed([
              {
                id: 'TEAG-1',
                title: 'Ship Home readers',
                status: 'in_progress',
                url: 'https://linear.example.com/TEAG-1',
                context: 'TEAG-1',
                due: '2026-10-23',
              },
            ]),
          )}
        />
      </>,
    )
    const meeting = screen.getByRole('link', { name: /Agnes Sync/ })
    expect(meeting.getAttribute('href')).toBe('https://calendar.example.com/e1')
    expect(meeting.getAttribute('target')).toBe('_blank')
    expect(screen.getByRole('link', { name: /Ship Home readers/ }).getAttribute('target')).toBe(
      '_blank',
    )
    expect(screen.queryByText(/is connected/)).toBeNull()
    expect(screen.getByText('Due today')).toBeTruthy()
    expect(screen.queryByText(/Due today ·/)).toBeNull()
    expect(screen.queryByText(/^In Progress$/)).toBeNull()
  })

  it('hands the real meeting to chat from Prepare', () => {
    const assign = vi.fn()
    vi.stubGlobal('location', { ...window.location, assign })
    render(
      <TodayCard
        runs={[]}
        now={now}
        groups={[
          withFeed(
            connected('meeting'),
            feed([
              {
                id: 'e1',
                title: 'Agnes Sync',
                start: '2026-10-23T08:20:00+02:00',
                end: '2026-10-23T09:00:00+02:00',
                url: 'https://calendar.example.com/e1',
                attendees: ['Ana', 'Petr'],
                description: 'Q4 numbers',
              },
              {
                id: 'e2',
                title: 'Focus time',
                start: '2026-10-23T11:00:00+02:00',
                end: '2026-10-23T12:00:00+02:00',
              },
            ]),
          ),
        ]}
      />,
    )
    expect(screen.getByText('Starts in 20 min')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Prepare for Focus time' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Prepare for Agnes Sync' }))
    const handoff = JSON.parse(sessionStorage.getItem(ASK_HANDOFF_KEY) ?? '{}')
    expect(handoff.text).toBe('Brief me for the Agnes Sync')
    expect(handoff.about).toMatchObject({
      kind: 'meeting',
      title: 'Agnes Sync',
      attendees: ['Ana', 'Petr'],
      description: 'Q4 numbers',
      url: 'https://calendar.example.com/e1',
    })
    expect(assign).toHaveBeenCalledWith('/chat')
    vi.unstubAllGlobals()
    sessionStorage.clear()
  })

  it('links each card to the full list', () => {
    render(
      <>
        <TodayCard
          runs={[]}
          groups={[
            withFeed(connected('meeting'), {
              ...feed([]),
              more_url: 'https://calendar.example.com/day',
            }),
          ]}
        />
        <TasksCard
          group={withFeed(connected('task'), {
            ...feed([]),
            more_url: 'https://linear.example.com/my-issues',
          })}
        />
      </>,
    )
    const calendar = screen.getByRole('link', { name: 'Calendar' })
    expect(calendar.getAttribute('href')).toBe('https://calendar.example.com/day')
    expect(calendar.getAttribute('target')).toBe('_blank')
    expect(screen.getByRole('link', { name: 'All issues' }).getAttribute('href')).toBe(
      'https://linear.example.com/my-issues',
    )
  })

  it('says plainly when there is nothing left today', () => {
    render(
      <>
        <TodayCard runs={[]} groups={[withFeed(connected('meeting'), feed([]))]} />
        <TasksCard group={withFeed(connected('task'), feed([]))} />
      </>,
    )
    expect(screen.getByText(/no more meetings/i)).toBeTruthy()
    expect(screen.getByText(/no open issues/i)).toBeTruthy()
  })

  it('offers chat when Home cannot read the connection', () => {
    const group = connected('task')
    render(
      <TasksCard
        group={withFeed(
          { ...group, source: { ...group.source, connectHref: '/plugins' } },
          { state: 'unavailable', items: [] },
        )}
      />,
    )
    expect(screen.getByText(/Linear.*connected/)).toBeTruthy()
    expect(screen.getByRole('button', { name: /issues/i })).toBeTruthy()
    expect(screen.getByRole('link', { name: /connection/i }).getAttribute('href')).toBe('/plugins')
  })

  it('shows a retryable failure instead of an empty list', () => {
    render(
      <TasksCard
        group={withFeed(connected('meeting'), {
          state: 'error',
          items: [],
          message: 'Google Calendar couldn’t be read right now.',
        })}
        onRetry={() => {}}
      />,
    )
    expect(screen.getByText('Google Calendar couldn’t be read right now.')).toBeTruthy()
    expect(screen.queryByText(/no more meetings/i)).toBeNull()
  })
})

describe('withFeed', () => {
  it('waits while loading and follows the server on sign-in', () => {
    expect(withFeed(connected('meeting'), undefined).state).toBe('loading')
    expect(withFeed(connected('meeting'), null).state).toBe('error')
    expect(withFeed(connected('task'), { state: 'expired', items: [] }).state).toBe('expired')
    const off: DayGroup = { ...connected('task'), state: 'not-connected' }
    expect(withFeed(off, undefined)).toBe(off)
  })

  it('marks all-day meetings and offers Join only with a call link', () => {
    const [allDay, call] = withFeed(
      connected('meeting'),
      feed([
        { id: 'a', title: 'Offsite', start: '2026-10-23', end: '2026-10-24', all_day: true },
        {
          id: 'b',
          title: 'Call',
          start: '2026-10-23T09:00:00Z',
          join_url: 'https://meet.example.com/x',
        },
      ]),
    ).items
    expect(allDay).toMatchObject({ kind: 'meeting', allDay: true, join: undefined })
    expect(call).toMatchObject({ join: { label: 'Join', href: 'https://meet.example.com/x' } })
  })
})

describe('a read that keeps failing', () => {
  const failed: DayFeed = {
    state: 'error',
    items: [],
    message: 'Linear couldn’t be read right now.',
    more_url: 'https://linear.example.com',
  }

  it('still links out to the tool', () => {
    render(<TasksCard group={withFeed(connected('task'), failed)} onRetry={() => {}} />)
    expect(screen.getByRole('link', { name: /issues/i }).getAttribute('href')).toBe(
      'https://linear.example.com',
    )
    expect(screen.queryByText(/admin/i)).toBeNull()
  })

  it('points to an admin after repeated retries', () => {
    render(<TasksCard group={withFeed(connected('task'), failed, 2)} onRetry={() => {}} />)
    expect(screen.getByText(/admin/i)).toBeTruthy()
    expect(screen.getByRole('button', { name: /retry/i })).toBeTruthy()
  })
})

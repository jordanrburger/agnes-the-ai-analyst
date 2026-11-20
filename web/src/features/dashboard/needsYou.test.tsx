import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { createApiClient } from '../../api/client'
import type { DayGroup, DayItem } from './dayModel'
import { NEEDS_SHOWN, Triage, WhatsNext, WorkspaceUpkeep } from './UpNext'

const now = new Date('2026-11-16T09:00:00Z')

function report(id: string): DayItem {
  return {
    kind: 'inbox',
    id,
    at: '2026-11-16T08:00:00Z',
    title: `Report ${id}`,
    action: { label: 'Review', href: '/inbox' },
    item: {
      id,
      kind: 'knowledge_report',
      title: `Report ${id}`,
      body: null,
      url: '/inbox',
      target_type: null,
      target_id: null,
      created_at: '2026-11-16T08:00:00Z',
    },
  } as unknown as DayItem
}

function queue(id: string): DayItem {
  const item = report(id) as Extract<DayItem, { kind: 'inbox' }>
  return {
    ...item,
    title: 'Proposals to review',
    item: { ...item.item, kind: 'admin_queue', target_type: 'proposals' },
  } as DayItem
}

function overdue(id: string): DayItem {
  return {
    kind: 'task',
    id,
    title: `Task ${id}`,
    key: `T-${id}`,
    action: { label: 'Open', href: 'https://linear.app/x' },
    status: 'started',
    stage: 'in_progress',
    due: '2026-11-12',
  } as unknown as DayItem
}

const group = (kind: DayGroup['kind'], items: DayItem[]): DayGroup =>
  ({ kind, source: { id: 's', name: 's' }, state: 'ready', items }) as DayGroup

function show({
  needs = [],
  tasks = [],
  isAdmin = true,
}: {
  needs?: DayItem[]
  tasks?: DayItem[]
  isAdmin?: boolean
}) {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <Triage
        api={createApiClient('csrf', 'http://localhost')}
        isAdmin={isAdmin}
        doneShown={false}
        needs={group('agent', needs)}
        tasks={group('task', tasks)}
        now={now}
      >
        <WhatsNext />
        <WorkspaceUpkeep />
      </Triage>
    </QueryClientProvider>,
  )
}

describe('Waiting on you', () => {
  it('lists the first things waiting on you once, with the rest behind Show more', () => {
    show({ needs: Array.from({ length: NEEDS_SHOWN + 2 }, (_, i) => report(String(i + 1))) })
    const list = screen.getByRole('list', { name: 'Waiting on you' })
    expect(list.querySelectorAll(':scope > *')).toHaveLength(NEEDS_SHOWN)
    expect(screen.queryAllByText('Report 1')).toHaveLength(1)
    expect(screen.queryByText(`Report ${NEEDS_SHOWN + 1}`)).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Show 2 more' })).toBeInTheDocument()
  })

  it('says plainly when nothing waits on you', () => {
    show({})
    expect(screen.queryByRole('list', { name: 'Waiting on you' })).not.toBeInTheDocument()
    expect(
      screen.getByText(
        'Nothing waits on you. When Agnes or a teammate needs your call, it shows up here.',
      ),
    ).toBeInTheDocument()
  })

  it('puts an overdue task under Today, not under Waiting on you', () => {
    show({ tasks: [overdue('1')] })
    expect(screen.getByRole('heading', { name: /Waiting on you/ })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: /^Today/ })).toBeInTheDocument()
    expect(screen.getByRole('list', { name: 'Today' })).toHaveTextContent('Task 1')
    expect(screen.queryByRole('list', { name: 'Waiting on you' })).not.toBeInTheDocument()
  })
})

describe('Workspace upkeep', () => {
  it('shows admin queues to an admin as one strip of links', () => {
    show({ needs: [queue('q')] })
    expect(screen.getByRole('heading', { name: /Workspace upkeep/ })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Proposals to review' })).toBeInTheDocument()
  })

  it('stays out of a member’s Home', () => {
    show({ needs: [queue('q')], isAdmin: false })
    expect(screen.queryByRole('heading', { name: /Workspace upkeep/ })).not.toBeInTheDocument()
    expect(screen.queryByText('Proposals to review')).not.toBeInTheDocument()
  })
})

import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { createApiClient } from '../../api/client'
import type { DayGroup, DayItem } from './dayModel'
import { NEEDS_SHOWN, Triage, WhatsNext, WorkspaceSection } from './UpNext'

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
  inboxFailed = false,
}: {
  needs?: DayItem[]
  tasks?: DayItem[]
  isAdmin?: boolean
  inboxFailed?: boolean
}) {
  render(
    <QueryClientProvider client={new QueryClient()}>
      <Triage
        api={createApiClient('csrf', 'http://localhost')}
        isAdmin={isAdmin}
        doneShown={false}
        needs={{ ...group('agent', needs), inboxFailed }}
        tasks={{ ...group('task', tasks), source: { id: 'linear', name: 'Linear' } }}
        now={now}
      >
        <WhatsNext />
        <WorkspaceSection />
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
    expect(screen.getByText('Nothing waits on you')).toBeInTheDocument()
  })

  it('lists an overdue Linear issue under From your connections, not Waiting on you, and leaves out Today without a calendar', () => {
    show({ tasks: [overdue('1')] })
    expect(screen.getByRole('list', { name: 'Linear' })).toHaveTextContent('Task 1')
    expect(screen.queryByRole('list', { name: 'Waiting on you' })).not.toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: /^Today/ })).not.toBeInTheDocument()
  })

  it('says so when decisions and requests did not load, instead of passing for complete', () => {
    show({ needs: [report('1')], inboxFailed: true })
    expect(screen.getByText(/Decisions and requests didn’t load/)).toBeInTheDocument()
    expect(screen.getByRole('list', { name: 'Waiting on you' })).toHaveTextContent('Report 1')
  })
})

describe('Needs an admin', () => {
  it('shows an admin the role work apart from their own, by area', () => {
    show({ needs: [queue('q')] })
    expect(screen.getByRole('heading', { name: /Needs an admin/ })).toBeInTheDocument()
    expect(screen.getByRole('list', { name: 'Store and knowledge' })).toHaveTextContent(
      'Proposals to review',
    )
    expect(screen.queryByRole('list', { name: 'Waiting on you' })).not.toBeInTheDocument()
  })

  it('stays out of a member’s Home', () => {
    show({ needs: [queue('q')], isAdmin: false })
    expect(screen.queryByRole('heading', { name: /Needs an admin/ })).not.toBeInTheDocument()
    expect(screen.queryByText('Proposals to review')).not.toBeInTheDocument()
  })
})

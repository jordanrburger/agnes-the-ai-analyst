import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { createApiClient } from '../../api/client'
import type { DayGroup, DayItem } from './dayModel'
import { NEEDS_SHOWN, Triage, UpNext, WhatsNext } from './UpNext'

const now = new Date('2026-11-16T09:00:00Z')

function task(id: string): DayItem {
  return {
    kind: 'task',
    id,
    title: `Task ${id}`,
    key: `T-${id}`,
    action: { label: 'Open', href: 'https://linear.app/x' },
    status: 'started',
    stage: 'started',
    due: '2026-11-12',
  } as unknown as DayItem
}

const group = (kind: DayGroup['kind'], items: DayItem[]): DayGroup =>
  ({ kind, source: { id: 's', name: 's' }, state: 'ready', items }) as DayGroup

function show(count: number) {
  const items = Array.from({ length: count }, (_, index) => task(String(index + 1)))
  render(
    <QueryClientProvider client={new QueryClient()}>
      <Triage
        api={createApiClient('csrf', 'http://localhost')}
        needs={group('agent', [])}
        tasks={group('task', items)}
        now={now}
      >
        <WhatsNext />
        <UpNext />
      </Triage>
    </QueryClientProvider>,
  )
}

describe('What’s next: Needs you', () => {
  it('lists the first things that need you once, with the rest behind Show more', () => {
    show(NEEDS_SHOWN + 2)
    const list = screen.getByRole('list', { name: 'Needs you' })
    expect(list.querySelectorAll(':scope > *')).toHaveLength(NEEDS_SHOWN)
    expect(screen.queryAllByText('Task 1')).toHaveLength(1)
    expect(screen.queryByText(`Task ${NEEDS_SHOWN + 1}`)).not.toBeInTheDocument()
  })

  it('keeps the list out when nothing needs you', () => {
    show(0)
    expect(screen.queryByRole('list', { name: 'Needs you' })).not.toBeInTheDocument()
    expect(screen.getByText('You’re clear. Nothing needs you right now.')).toBeInTheDocument()
  })

  it('shows what needs you next to what is coming up', () => {
    show(1)
    expect(screen.getByRole('heading', { name: /Needs you/ })).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: /Coming up/ })).toBeInTheDocument()
  })
})

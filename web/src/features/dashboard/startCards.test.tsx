import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { createApiClient } from '../../api/client'
import type { DayGroup, DayItem } from './dayModel'
import { START_SHOWN, StartCards, Triage, UpNext } from './UpNext'

const now = new Date('2026-11-16T09:00:00Z')

function task(id: string): DayItem {
  return {
    kind: 'task',
    id,
    title: `Task ${id}`,
    key: `T-${id}`,
    action: { label: 'Open', href: 'https://linear.app/x' },
    status: 'blocked',
    stage: 'blocked',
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
        <StartCards />
        <UpNext />
      </Triage>
    </QueryClientProvider>,
  )
}

describe('Start here', () => {
  it('puts the first things that need you on cards and leaves the rest to Needs you', () => {
    show(START_SHOWN + 2)
    const cards = screen.getByRole('list', { name: 'Start here' })
    expect(cards.querySelectorAll('[role="listitem"]')).toHaveLength(START_SHOWN)
    expect(screen.getAllByRole('button', { name: 'Help me' })).toHaveLength(START_SHOWN)
    expect(screen.getByText(`Task ${START_SHOWN + 1}`)).toBeInTheDocument()
    expect(screen.queryAllByText('Task 1')).toHaveLength(1)
  })

  it('keeps every card slot quiet when nothing needs you', () => {
    show(0)
    expect(screen.queryByRole('list', { name: 'Start here' })).not.toBeInTheDocument()
  })
})

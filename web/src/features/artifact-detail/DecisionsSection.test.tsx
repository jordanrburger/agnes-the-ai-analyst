import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { ArtifactDetailApi, Decision } from './api'
import { decisionAnchor } from './DecisionRow'
import { DecisionsSection, FLASH_MS } from './DecisionsSection'
import { InRouter } from '../../test-router'

const decision = (over: Partial<Decision>): Decision => ({
  id: 'd1',
  artifact_id: 'a1',
  created_at: '2026-10-01T10:00:00Z',
  updated_at: '2026-10-01T10:00:00Z',
  decided_at: '2026-10-01T10:00:00Z',
  outcome: 'accepted',
  title: 'Old price',
  statement: '',
  rationale: '',
  source_threads: [],
  superseded: false,
  ...over,
})

const ROWS = [
  decision({ id: 'old', title: 'Old price', superseded: true, superseded_by_id: 'new' }),
  decision({ id: 'new', title: 'New price', supersedes_id: 'old' }),
]

function renderSection() {
  render(
    <InRouter>
      <QueryClientProvider client={new QueryClient()}>
        <DecisionsSection
          client={{} as ArtifactDetailApi}
          artifactId="a1"
          data={{ data: ROWS, may_manage: false }}
          canWrite={false}
          aiAvailable={false}
          head={1}
          liveVersions={[1]}
          onChanged={() => {}}
        />
      </QueryClientProvider>
    </InRouter>,
  )
}

afterEach(() => vi.useRealTimers())

describe('DecisionsSection', () => {
  it('strikes through a superseded decision title', () => {
    renderSection()
    expect(screen.getByText('Old price')).toHaveClass('tw:line-through')
    expect(screen.getByText('New price')).not.toHaveClass('tw:line-through')
  })

  it('highlights the decision a jump link opens, for two seconds', () => {
    vi.useFakeTimers()
    renderSection()
    fireEvent.click(screen.getByText('Old price'))
    fireEvent.click(screen.getByRole('button', { name: 'New price' }))
    const target = document.getElementById(decisionAnchor('new'))
    expect(target).toHaveAttribute('data-flash')
    act(() => vi.advanceTimersByTime(FLASH_MS))
    expect(target).not.toHaveAttribute('data-flash')
  })
})

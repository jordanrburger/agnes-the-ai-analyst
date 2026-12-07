import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { ActivityList } from './ActivityList'

describe('ActivityList', () => {
  it('opens a row as a whole and names it by what, which and when', async () => {
    const onOpen = vi.fn()
    render(
      <ActivityList
        search={{ bounded: 'A test fixture.' }}
        label="Runs"
        items={[
          {
            id: 'r1',
            tone: 'failed',
            title: 'Failed',
            context: 'Close-day check',
            when: 'yesterday',
            onOpen,
          },
        ]}
      />,
    )
    await userEvent.click(
      screen.getByRole('button', { name: 'Failed, Close-day check, yesterday' }),
    )
    expect(onOpen).toHaveBeenCalledOnce()
  })

  it('opens a table row as a whole when it has onOpen', async () => {
    const onOpen = vi.fn()
    render(
      <ActivityList
        search={{ bounded: 'A test fixture.' }}
        label="Schedules"
        layout="table"
        columns={['Schedule', 'Last run', 'Next run']}
        items={[{ id: 's1', tone: 'ready', title: 'Digest', onOpen }]}
      />,
    )
    await userEvent.click(screen.getByRole('button', { name: /Digest/ }))
    expect(onOpen).toHaveBeenCalledOnce()
  })
})

interface Run {
  id: string
  tone: 'failed' | 'found' | 'running'
  at: string
  fold?: string
}

const NOW = new Date(2026, 9, 15, 14, 0)
const at = (days: number, hour: number) => new Date(2026, 9, 15 - days, hour).toISOString()
const RUNS: Run[] = [
  { id: 'a', tone: 'found', at: at(0, 8) },
  { id: 'b', tone: 'failed', at: at(1, 8), fold: 'crm' },
  { id: 'c', tone: 'failed', at: at(2, 8), fold: 'crm' },
  { id: 'd', tone: 'failed', at: at(3, 8), fold: 'crm' },
  { id: 'e', tone: 'found', at: at(30, 8) },
]

function feed(
  props: {
    items?: Run[]
    selectedId?: string | null
    selectedPanel?: React.ReactNode
    onActivate?: () => void
  } = {},
) {
  return (
    <ActivityList
      search={{ bounded: 'A test fixture.' }}
      layout="feed"
      label="Runs"
      now={NOW}
      items={props.items ?? RUNS}
      id={(run) => run.id}
      moment={(run) => run.at}
      status={(run) => ({ tone: run.tone })}
      title={(run) => `run ${run.id}`}
      sub={(run) => (run.fold ? 'reason' : undefined)}
      foldKey={(run) => run.fold}
      selectedId={props.selectedId ?? null}
      selectedPanel={props.selectedPanel}
      onActivate={props.onActivate ?? (() => {})}
    />
  )
}

describe('ActivityList feed', () => {
  it('groups by period and folds consecutive identical items into one row', async () => {
    render(feed())
    expect(screen.getAllByRole('heading', { level: 3 })).toHaveLength(3)
    expect(screen.getAllByRole('option')).toHaveLength(2)
    const fold = screen.getByRole('button', { expanded: false })
    await userEvent.click(fold)
    expect(screen.getAllByRole('option')).toHaveLength(5)
    const unfolded = within(fold.closest<HTMLElement>('[role="group"]')!).getAllByRole('option')
    expect(unfolded).toHaveLength(3)
    for (const row of unfolded) {
      expect(row.textContent?.match(/Failed/g) ?? []).toHaveLength(1)
      expect(row).not.toHaveTextContent('reason')
    }
    await userEvent.click(screen.getByRole('button', { expanded: true }))
    expect(screen.getAllByRole('option')).toHaveLength(2)
  })

  it('opens the selected row with its panel underneath', () => {
    render(feed({ selectedId: 'a', selectedPanel: <p>Took 1 min</p> }))
    const row = screen.getByRole('option', { name: /run a/ })
    expect(row).toHaveAttribute('aria-expanded', 'true')
    expect(
      within(row.closest<HTMLElement>('[role="group"]')!).getByText('Took 1 min'),
    ).toBeVisible()
  })

  it('opens a fold that holds the selected item and activates a row on click', async () => {
    const onActivate = vi.fn()
    render(feed({ selectedId: 'c', onActivate }))
    expect(screen.getByRole('option', { selected: true })).toBeInTheDocument()
    await userEvent.click(screen.getAllByRole('option')[0]!)
    expect(onActivate).toHaveBeenCalledWith(expect.objectContaining({ id: 'a' }))
  })

  it('is one Tab stop and moves focus with the arrow keys', async () => {
    render(feed({ selectedId: 'a' }))
    const [first, last] = screen.getAllByRole('option')
    expect(first).toHaveAttribute('tabindex', '0')
    first!.focus()
    await userEvent.keyboard('{ArrowDown}{ArrowDown}')
    expect(last).toHaveFocus()
    await userEvent.keyboard('{ArrowUp}{ArrowUp}')
    expect(first).toHaveFocus()
  })
})

describe('ActivityList quick filter', () => {
  it('hands the term to a server search and keeps the rows it is given', async () => {
    const onSearch = vi.fn()
    const items = Array.from({ length: 7 }, (_, i) => ({
      id: `r${i}`,
      tone: 'ready' as const,
      title: `Run ${i}`,
    }))
    render(
      <ActivityList
        label="Runs"
        items={items}
        search={{ onSearch, noun: { one: 'run', other: 'runs' } }}
      />,
    )
    await userEvent.type(screen.getByRole('searchbox', { name: 'Search runs' }), 'x')
    expect(onSearch).toHaveBeenLastCalledWith('x')
    expect(
      within(screen.getByRole('list', { name: 'Runs' })).getAllByRole('listitem'),
    ).toHaveLength(7)
  })
})

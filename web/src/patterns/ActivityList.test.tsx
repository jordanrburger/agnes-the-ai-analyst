import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { ActivityList } from './ActivityList'

describe('ActivityList', () => {
  it('opens a row as a whole and names it by what, which and when', async () => {
    const onOpen = vi.fn()
    render(
      <ActivityList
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

  it('gives a row its own buttons and keeps the raw value behind the words on hover', () => {
    render(
      <ActivityList
        label="Schedules"
        items={[
          {
            id: 's1',
            tone: 'ready',
            title: 'Close-day check',
            context: 'Monthly on the 1st at 08:00',
            contextHint: 'cron 0 6 1 * *',
            when: 'Next Nov 1',
            actions: [{ label: 'Run now', onClick: () => {} }],
          },
        ]}
      />,
    )
    expect(screen.getByRole('button', { name: 'Run now' })).toBeInTheDocument()
    expect(screen.getByText('Monthly on the 1st at 08:00')).toHaveAttribute(
      'title',
      'cron 0 6 1 * *',
    )
  })
})

describe('ActivityList table', () => {
  function Table({ open, current = false }: { open: boolean; current?: boolean }) {
    return (
      <ActivityList
        label="Schedules"
        layout="table"
        columns={['Schedule', 'Last run', 'Next run']}
        items={[
          {
            id: 's1',
            tone: 'failed',
            title: 'Close-day ledger check',
            context: 'Monthly on the 1st at 08:00',
            outcome: 'Failed · 2 h ago',
            when: 'Tomorrow 10:00 AM',
            open,
            current,
            onToggle: () => {},
            panel: <p>Latest runs</p>,
          },
        ]}
      />
    )
  }

  it('marks the last-run outcome with its own status, not the schedule name', () => {
    render(
      <ActivityList
        label="Schedules"
        layout="table"
        columns={['Schedule', 'Last run', 'Next run']}
        items={[
          {
            id: 's1',
            tone: 'needs-you',
            title: 'Friday accruals digest',
            outcome: <b>Failed</b>,
            outcomeTone: 'failed',
            outcomeDetail: '2 days ago',
            onToggle: () => {},
          },
          {
            id: 's2',
            tone: 'ready',
            title: 'Intercompany match',
            outcome: <b>Done</b>,
            outcomeDetail: 'yesterday',
            onToggle: () => {},
          },
        ]}
      />,
    )
    const [failed, done] = screen.getAllByRole('listitem')
    const failedCell = failed!.querySelector('.activity-row__cell--outcome')!
    expect(failedCell.querySelector('.status-mark')).toHaveAttribute('data-colour', 'destructive')
    expect(failedCell.querySelector('.status-mark')).toHaveAttribute('aria-hidden', 'true')
    expect(failed!.querySelector('.activity-row__toggle .status-mark')).toBeNull()
    expect(done!.querySelector('.status-mark')).toBeNull()
  })

  it('keeps the outcome and its time as two unbreakable parts of the last-run cell', () => {
    render(
      <ActivityList
        label="Schedules"
        layout="table"
        columns={['Schedule', 'Last run', 'Next run']}
        items={[
          {
            id: 's1',
            tone: 'needs-you',
            title: 'Monday pipeline digest',
            outcome: <b>Asked you something</b>,
            outcomeDetail: 'yesterday',
            when: 'Tomorrow 10:00 AM',
            onToggle: () => {},
          },
        ]}
      />,
    )
    const row = screen.getByRole('listitem')
    expect(row).toHaveTextContent('Last run: Asked you something · yesterday')
    expect(row.querySelector('.activity-row__outcome')).toHaveTextContent('Asked you something')
    expect(row.querySelector('.activity-row__outcome-detail')).toHaveTextContent('· yesterday')
  })

  it('names each value by its column', () => {
    render(<Table open={false} />)
    const row = screen.getByRole('listitem')
    expect(row).toHaveTextContent('Last run: Failed · 2 h ago')
    expect(row).toHaveTextContent('Next run: Tomorrow 10:00 AM')
  })

  it('points the toggle at the panel it opens, and renders the panel only when open', () => {
    const { rerender } = render(<Table open={false} />)
    const toggle = screen.getByRole('button', { name: /Close-day ledger check/ })
    expect(toggle).toHaveAttribute('aria-expanded', 'false')
    expect(screen.queryByText('Latest runs')).not.toBeInTheDocument()
    rerender(<Table open />)
    expect(toggle).toHaveAttribute('aria-expanded', 'true')
    const panel = screen.getByText('Latest runs').parentElement!
    expect(toggle).toHaveAttribute('aria-controls', panel.id)
    expect(panel.id).not.toBe('')
  })

  it('holds an open or current row and its panel in one list item block', () => {
    const { rerender } = render(<Table open={false} />)
    const item = screen.getByRole('listitem')
    expect(item).not.toHaveAttribute('data-open')
    expect(item).not.toHaveAttribute('data-current')
    rerender(<Table open current />)
    expect(item).toHaveAttribute('data-open')
    expect(item).toHaveAttribute('data-current')
    expect(within(item).getByText('Latest runs')).toBeInTheDocument()
    rerender(<Table open={false} current />)
    expect(item).not.toHaveAttribute('data-open')
    expect(item).toHaveAttribute('data-current')
  })

  it('opens a table row as a whole when it has onOpen', async () => {
    const onOpen = vi.fn()
    render(
      <ActivityList
        label="Schedules"
        layout="table"
        columns={['Schedule', 'Last run', 'Next run']}
        items={[{ id: 's1', tone: 'ready', title: 'Digest', detail: 'Weekly', onOpen }]}
      />,
    )
    expect(screen.getByText('Weekly')).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: /Digest/ }))
    expect(onOpen).toHaveBeenCalledOnce()
  })
})

describe('ActivityList compact', () => {
  it('renders one opening row per run', () => {
    render(
      <ActivityList
        label="Latest runs"
        layout="compact"
        items={[
          {
            id: 'r1',
            tone: 'failed',
            title: 'Failed',
            detail: "couldn't reach Keboola",
            onOpen: () => {},
          },
          { id: 'r2', tone: 'ready', title: 'Done', when: '2 d ago', onOpen: () => {} },
        ]}
      />,
    )
    const list = screen.getByRole('list', { name: 'Latest runs' })
    expect(within(list).getAllByRole('listitem')).toHaveLength(2)
    expect(within(list).getByRole('button', { name: 'Done, 2 d ago' })).toBeInTheDocument()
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

function feed(props: { items?: Run[]; selectedId?: string | null; onActivate?: () => void } = {}) {
  return (
    <ActivityList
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
      onActivate={props.onActivate ?? (() => {})}
    />
  )
}

describe('ActivityList feed', () => {
  it('groups by period and folds consecutive identical items into one row', async () => {
    render(feed())
    expect(screen.getAllByRole('heading', { level: 4 })).toHaveLength(3)
    expect(screen.getAllByRole('option')).toHaveLength(2)
    const fold = screen.getByRole('button', { expanded: false })
    await userEvent.click(fold)
    expect(screen.getAllByRole('option')).toHaveLength(5)
    await userEvent.click(screen.getByRole('button', { expanded: true }))
    expect(screen.getAllByRole('option')).toHaveLength(2)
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

  it('shows the empty and loading states', () => {
    const { rerender } = render(feed({ items: [] }))
    expect(screen.queryByRole('listbox')).not.toBeInTheDocument()
    expect(document.querySelector('[data-state-kind="empty"]')).not.toBeNull()
    rerender(
      <ActivityList
        layout="feed"
        label="Runs"
        items={[]}
        loading
        id={() => ''}
        moment={() => null}
        status={() => ({ tone: 'ready' })}
        title={() => ''}
        onActivate={() => {}}
      />,
    )
    expect(document.querySelector('[data-state-kind="empty"]')).toBeNull()
  })
})

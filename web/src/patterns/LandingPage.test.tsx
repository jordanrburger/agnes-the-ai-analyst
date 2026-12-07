import {
  createMemoryHistory,
  createRootRoute,
  createRouter,
  RouterProvider,
} from '@tanstack/react-router'
import { fireEvent, render, screen } from '@testing-library/react'
import type { ReactNode } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { AskBar } from './AskBar'
import {
  LandingArtifacts,
  LandingCard,
  LandingToggles,
  LandingList,
  LandingRunRow,
} from './LandingPage'
import { MetricTile, MetricTileSuggested } from './MetricTile'

async function mount(node: ReactNode) {
  const history = createMemoryHistory({ initialEntries: ['/'] })
  const router = createRouter({
    routeTree: createRootRoute({ component: () => <>{node}</> }),
    history,
  })
  render(<RouterProvider router={router} />)
  await screen.findAllByRole('link')
}

describe('LandingRunRow and LandingArtifacts', () => {
  it('shows a run’s time, name, line and state word, and recent artifacts as cards', async () => {
    await mount(
      <>
        <LandingRunRow
          time="09:00"
          title="Daily churn scan"
          sub="Notion sign-in expired."
          state="failed"
          href="/agents?open=a"
        />
        <LandingArtifacts
          label="Recent"
          items={[{ key: 'c', title: 'MRR bridge', seed: 'c', meta: 'You · 2 h ago', href: '/c' }]}
        />
      </>,
    )
    expect(screen.getByText('Failed')).toHaveAttribute('data-state', 'failed')
    expect(screen.getByText('Notion sign-in expired.')).toBeInTheDocument()
    const card = screen.getByRole('link', { name: /MRR bridge/ })
    expect(card).toHaveAttribute('href', '/c')
    expect(card).toHaveTextContent('You · 2 h ago')
  })
})

describe('LandingList', () => {
  it('shows the first rows and expands in place to show all', () => {
    render(
      <LandingList
        label="Tasks"
        shown={2}
        items={['One', 'Two', 'Three']}
        itemKey={(t) => t}
        search={{ bounded: 'A test fixture.' }}
      >
        {(t) => <span>{t}</span>}
      </LandingList>,
    )
    expect(screen.queryByText('Three')).toBeNull()
    const more = screen.getByRole('button', { name: 'Show all 3' })
    expect(more).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(more)
    expect(screen.getByText('Three')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Show fewer' })).toHaveAttribute(
      'aria-expanded',
      'true',
    )
  })
})

describe('MetricTileSuggested', () => {
  it('links the whole tile to its report and says where the figure comes from', async () => {
    await mount(
      <MetricTileSuggested
        label="Daily overdue invoices"
        value="31,200 EUR"
        href="/agents?open=a&run=r"
        change={{ movement: 'up', tone: 'neutral', text: '37% vs last report' }}
        stale
      />,
    )
    const tile = screen.getByRole('link', { name: /31,200 EUR/ })
    expect(tile).toHaveAttribute('href', '/agents?open=a&run=r')
    expect(screen.getByText('From a report')).toBeInTheDocument()
    expect(screen.getByText('37% vs last report')).toBeInTheDocument()
    expect(screen.getByText('Stale')).toBeInTheDocument()
  })
})

describe('AskBar suggestions', () => {
  it('sends a card’s visible question in one click', () => {
    const onSend = vi.fn()
    render(
      <AskBar
        label="Ask"
        placeholder="Ask"
        value=""
        onChange={() => undefined}
        onSend={onSend}
        suggestions={[
          {
            id: 'a',
            label: 'Which 4 invoices went overdue, and who owns them?',
            reason: 'From Daily overdue invoices',
            tone: 'good',
          },
        ]}
      />,
    )
    expect(screen.getByText('From Daily overdue invoices')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /Which 4 invoices/ }))
    expect(onSend).toHaveBeenCalledWith('Which 4 invoices went overdue, and who owns them?')
  })
})

describe('LandingToggles and LandingCard', () => {
  it('lists switches and reports a change by key', () => {
    const onToggle = vi.fn()
    render(
      <LandingToggles
        label="Show in Today"
        onToggle={onToggle}
        items={[
          { key: 'runs', label: 'Agent runs', checked: true },
          {
            key: 'more:slack',
            label: 'Messages · Slack',
            description: 'Coming with Slack',
            checked: false,
            disabled: true,
          },
        ]}
      />,
    )
    const runs = screen.getByRole('switch', { name: 'Agent runs' })
    expect(runs).toBeChecked()
    fireEvent.click(runs)
    expect(onToggle).toHaveBeenCalledWith('runs', false)
    expect(screen.getByRole('switch', { name: 'Messages · Slack' })).toBeDisabled()
    expect(screen.getByText('Coming with Slack')).toBeInTheDocument()
  })

  it('folds an empty card into one line and shows skeleton rows while loading', () => {
    const { container, rerender } = render(
      <LandingCard title="New for you" empty="You’re caught up">
        <p>Row</p>
      </LandingCard>,
    )
    expect(screen.getByText('You’re caught up')).toBeInTheDocument()
    expect(screen.queryByText('Row')).toBeNull()
    expect(container.querySelector('.landing-card--strip')).not.toBeNull()
    rerender(
      <LandingCard title="New for you" empty="You’re caught up" loading>
        <p>Row</p>
      </LandingCard>,
    )
    expect(screen.getByLabelText('Loading')).toBeInTheDocument()
    expect(container.querySelector('.landing-card--strip')).toBeNull()
  })
})

describe('MetricTile Why', () => {
  it('offers Why the same way on every tile, calm, bad or stale', async () => {
    const tile = (tone: 'good' | 'bad', stale = false) => (
      <MetricTile
        label={`${tone}${stale ? ' stale' : ''}`}
        state={{ kind: 'ready', value: '1', change: { movement: 'up', tone, text: '+1' } }}
        href="/r"
        source="Report"
        stale={stale}
        onAsk={() => undefined}
      />
    )
    await mount(
      <>
        {tile('good')}
        {tile('bad')}
        {tile('good', true)}
      </>,
    )
    const why = (label: string) => screen.getByRole('button', { name: `Ask why ${label} changed` })
    for (const label of ['good', 'bad', 'good stale']) expect(why(label)).toBeInTheDocument()
  })
})

describe('MetricTile anatomy', () => {
  it('keeps the short change for narrow tiles and shows a failed refresh with its action', () => {
    render(
      <MetricTile
        label="Revenue"
        state={{
          kind: 'ready',
          value: '€1.2M',
          change: { movement: 'up', tone: 'good', text: '8.0% vs previous', short: '+8.0%' },
        }}
        stale
        problem={{ text: 'Couldn’t refresh', action: <button type="button">Retry</button> }}
      />,
    )
    expect(screen.getByText(/better than before/)).toHaveTextContent(/8\.0% vs previous/)
    expect(screen.getByText('+8.0%')).toHaveAttribute('aria-hidden', 'true')
    expect(screen.getByText('Couldn’t refresh')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Retry' })).toBeInTheDocument()
  })
})

describe('MetricTile card', () => {
  it('opens the artifact from the whole card and removes it from Home without a menu', async () => {
    const onRemove = vi.fn()
    await mount(
      <MetricTile
        label="Revenue"
        href="/artifacts/a1"
        source="Revenue pulse"
        state={{ kind: 'ready', value: '€1.2M' }}
        onRemove={onRemove}
      />,
    )
    expect(screen.getByRole('link', { name: 'Revenue' })).toHaveAttribute('href', '/artifacts/a1')
    expect(screen.queryByRole('button', { name: /actions/ })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: /unpin revenue/i }))
    expect(onRemove).toHaveBeenCalledOnce()
  })

  it('never offers Why on a number that could not load', async () => {
    await mount(
      <MetricTile
        label="Win rate"
        href="/artifacts/a2"
        state={{ kind: 'unavailable', title: 'Couldn’t load' }}
        onAsk={() => undefined}
        onRemove={() => undefined}
      />,
    )
    expect(screen.getByText('Couldn’t load')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Ask why/ })).toBeNull()
    expect(screen.getByRole('button', { name: /unpin win rate/i })).toBeInTheDocument()
  })
})

describe('LandingList quick filter', () => {
  it('searches every row, not only the shown ones', () => {
    const rows = ['One', 'Two', 'Three', 'Four', 'Five', 'Six', 'Seven']
    render(
      <LandingList
        label="Tasks"
        shown={2}
        items={rows}
        itemKey={(t) => t}
        search={{ text: (t) => t, noun: { one: 'task', other: 'tasks' } }}
      >
        {(t) => <span>{t}</span>}
      </LandingList>,
    )
    fireEvent.change(screen.getByRole('searchbox', { name: 'Search tasks' }), {
      target: { value: 'seven' },
    })
    expect(screen.getByText('Seven')).toBeInTheDocument()
    expect(screen.queryByText('One')).toBeNull()
    expect(screen.queryByRole('button', { name: /Show all/ })).toBeNull()
  })
})

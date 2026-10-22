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
import { LandingCustomize, LandingEmpty, LandingPickup, LandingRunRow } from './LandingPage'
import { MetricTileSuggested } from './MetricTile'

async function mount(node: ReactNode) {
  const history = createMemoryHistory({ initialEntries: ['/'] })
  const router = createRouter({
    routeTree: createRootRoute({ component: () => <>{node}</> }),
    history,
  })
  render(<RouterProvider router={router} />)
  await screen.findAllByRole('link')
}

describe('LandingRunRow and LandingPickup', () => {
  it('shows a run’s time, name, line and state word, and recent items with their kind', async () => {
    await mount(
      <>
        <LandingRunRow
          time="09:00"
          title="Daily churn scan"
          sub="Notion sign-in expired."
          state="failed"
          href="/agents?open=a"
        />
        <LandingPickup
          label="Recent"
          items={[
            { key: 'c', kind: 'chat', label: 'Why did MRR dip?', meta: 'Chat · 2 h', href: '/c' },
          ]}
        />
      </>,
    )
    expect(screen.getByText('Failed')).toHaveAttribute('data-state', 'failed')
    expect(screen.getByText('Notion sign-in expired.')).toBeInTheDocument()
    const chip = screen.getByRole('link', { name: /Why did MRR dip\?/ })
    expect(chip).toHaveAttribute('href', '/c')
    expect(chip).toHaveAttribute('title', 'Why did MRR dip? · Chat · 2 h')
    expect(screen.queryByText('Chat · 2 h')).toBeNull()
  })
})

describe('LandingEmpty', () => {
  it('names the situation and offers one next step', () => {
    render(
      <LandingEmpty title="No data yet" action={<button type="button">Ask</button>}>
        Ask an admin.
      </LandingEmpty>,
    )
    expect(screen.getByRole('heading', { name: 'No data yet' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Ask' })).toBeInTheDocument()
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

describe('LandingCustomize', () => {
  it('lists each group’s switches and reports a change by key', async () => {
    const onToggle = vi.fn()
    render(
      <LandingCustomize
        open
        onOpenChange={() => undefined}
        title="Customize Home"
        onToggle={onToggle}
        groups={[
          { title: 'Sections', items: [{ key: 'today', label: 'Today', checked: true }] },
          {
            title: 'Show in Today',
            items: [
              {
                key: 'more:slack',
                label: 'Messages · Slack',
                description: 'Coming with Slack',
                checked: false,
                disabled: true,
              },
            ],
          },
        ]}
      />,
    )
    const today = await screen.findByRole('switch', { name: 'Today' })
    expect(today).toBeChecked()
    fireEvent.click(today)
    expect(onToggle).toHaveBeenCalledWith('today', false)
    expect(screen.getByRole('switch', { name: 'Messages · Slack' })).toBeDisabled()
    expect(screen.getByText('Coming with Slack')).toBeInTheDocument()
  })
})

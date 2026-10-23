import {
  createMemoryHistory,
  createRootRoute,
  createRouter,
  RouterProvider,
} from '@tanstack/react-router'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it } from 'vitest'
import { ChartTile, KpiTiles } from './KpiCharts'

describe('KpiTiles', () => {
  it('renders each tile as a labelled value inside the named group', () => {
    render(
      <KpiTiles
        label="Your activity"
        tiles={[{ label: 'Sessions', value: '21', footnote: 'last 30 days' }]}
      />,
    )
    const group = screen.getByRole('group', { name: 'Your activity' })
    expect(within(group).getByText('Sessions')).toBeInTheDocument()
    expect(within(group).getByText('21')).toBeInTheDocument()
  })

  it('turns a tile with an href into a link that sets its filter in the URL', async () => {
    const history = createMemoryHistory({ initialEntries: ['/admin/telemetry'] })
    const router = createRouter({
      routeTree: createRootRoute({
        component: () => (
          <KpiTiles
            label="Telemetry"
            tiles={[
              { label: 'Events', value: '1,204', href: '/admin/telemetry', current: true },
              { label: 'Errors', value: '17', href: '/admin/telemetry?only_errors=1' },
            ]}
          />
        ),
      }),
      history,
    })
    render(<RouterProvider router={router} />)
    const errors = await screen.findByRole('link', { name: /Errors/ })
    await userEvent.click(errors)
    expect(history.location.search).toBe('?only_errors=1')
  })

  it('keeps the number itself as the link in today’s look', () => {
    render(
      <KpiTiles
        label="Needs you"
        tiles={[
          {
            label: 'Submissions to review',
            value: 3,
            valueLink: { href: '/admin/store', label: 'Review: Submissions to review (3)' },
          },
        ]}
      />,
    )
    expect(
      screen.getByRole('link', { name: 'Review: Submissions to review (3)' }),
    ).toHaveTextContent('3')
  })

  it('renders nothing without tiles', () => {
    render(<KpiTiles label="Your activity" tiles={[]} />)
    expect(screen.queryByRole('group')).not.toBeInTheDocument()
  })
})

describe('ChartTile', () => {
  it('shows the empty message instead of a chart when there is no data', () => {
    render(
      <ChartTile
        title="Daily rhythm"
        kind="bar"
        data={[]}
        xKey="day"
        series={[{ dataKey: 'sessions' }]}
        empty="No sessions in this period."
      />,
    )
    expect(screen.getByRole('heading', { name: 'Daily rhythm' })).toBeInTheDocument()
    expect(screen.getByText('No sessions in this period.')).toBeInTheDocument()
  })
})

describe('KpiTiles in the new look', () => {
  afterEach(() => {
    delete document.documentElement.dataset.look
  })

  it('renders the Home number card with its footnote, trend and selected link', () => {
    document.documentElement.dataset.look = 'next'
    const { container } = render(
      <KpiTiles
        label="Adoption"
        tiles={[
          {
            label: 'Sessions',
            value: '7,921',
            footnote: 'Claude Code',
            trend: { direction: 'down', text: '3.2% vs last week', goodWhen: 'up' },
            spark: {
              data: [
                { d: 'a', n: 3 },
                { d: 'b', n: 5 },
              ],
              xKey: 'd',
              dataKey: 'n',
              name: 'n',
            },
            href: '/admin/adoption',
            current: true,
          },
        ]}
      />,
    )
    expect(container.querySelector('.metric-tile')).not.toBeNull()
    expect(container.querySelector('.stat-card, [class*="StatCard"]')).toBeNull()
    expect(screen.getByRole('link', { name: 'Sessions' })).toHaveAttribute('aria-current', 'true')
    expect(screen.getByText('Claude Code')).toBeInTheDocument()
    expect(screen.getByText('3.2% vs last week').closest('.delta-chip')).toHaveAttribute(
      'data-tone',
      'bad',
    )
    expect(container.querySelector('svg.sparkline')).not.toBeNull()
  })

  it('colours a change by the metric’s own polarity, neutral when none is given', () => {
    document.documentElement.dataset.look = 'next'
    render(
      <KpiTiles
        label="Health"
        tiles={[
          {
            label: 'Tool errors',
            value: '17',
            trend: { direction: 'up', text: '4 more than last week', goodWhen: 'down' },
          },
          { label: 'Sessions', value: '210', trend: { direction: 'up', text: '12 more' } },
        ]}
      />,
    )
    expect(screen.getByText('4 more than last week').closest('.delta-chip')).toHaveAttribute(
      'data-tone',
      'bad',
    )
    expect(screen.getByText('12 more').closest('.delta-chip')).toHaveAttribute(
      'data-tone',
      'neutral',
    )
  })

  it('makes the whole card the link when the number links somewhere', () => {
    document.documentElement.dataset.look = 'next'
    render(
      <KpiTiles
        label="Needs you"
        tiles={[
          {
            label: 'Submissions to review',
            value: 3,
            valueLink: { href: '/admin/store', label: 'Review: Submissions to review (3)' },
          },
        ]}
      />,
    )
    const link = screen.getByRole('link', { name: 'Review: Submissions to review (3)' })
    expect(link).toHaveAttribute('href', '/admin/store')
    expect(link).toHaveClass('metric-tile__link')
    expect(screen.getAllByRole('link')).toHaveLength(1)
  })

  it('puts a chart on the same card surface', () => {
    document.documentElement.dataset.look = 'next'
    const { container } = render(
      <ChartTile
        title="Daily rhythm"
        kind="bar"
        data={[]}
        xKey="day"
        series={[{ dataKey: 'sessions' }]}
        empty="No sessions in this period."
      />,
    )
    expect(container.querySelector('.chart-tile')).not.toBeNull()
    expect(screen.getByRole('heading', { name: 'Daily rhythm' })).toBeInTheDocument()
  })
})

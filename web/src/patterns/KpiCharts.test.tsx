import {
  createMemoryHistory,
  createRootRoute,
  createRouter,
  RouterProvider,
} from '@tanstack/react-router'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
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
  it('keeps tabular values and KPI tiles when chart code cannot load', async () => {
    vi.resetModules()
    vi.doMock('@keboola/design/charts', () => {
      throw new Error('Chart download failed')
    })
    try {
      const { ChartTile: LazyChartTile, KpiTiles: LazyKpiTiles } = await import('./KpiCharts')
      const data = [{ day: 'Oct 1', sessions: 3 }]
      render(
        <>
          <LazyChartTile
            title="Daily sessions"
            label="Daily sessions in October"
            kind="bar"
            data={data}
            xKey="day"
            series={[{ dataKey: 'sessions', name: 'Sessions' }]}
            empty="No sessions."
          />
          <LazyKpiTiles
            label="Your activity"
            tiles={[
              {
                label: 'Sessions',
                value: 3,
                spark: { data, xKey: 'day', dataKey: 'sessions', name: 'Sessions' },
              },
            ]}
          />
        </>,
        { onCaughtError: () => {} },
      )
      expect(await screen.findByRole('button', { name: 'Reload page' })).toBeInTheDocument()
      expect(screen.getByRole('row', { name: 'Oct 1 3' })).toBeInTheDocument()
      expect(screen.getByRole('group', { name: 'Your activity' })).toHaveTextContent('Sessions3')
    } finally {
      vi.doUnmock('@keboola/design/charts')
      vi.resetModules()
    }
  })

  it.each(['bar', 'line', 'area'] as const)(
    'TEAG-585: populated %s charts identify their metric and period at each keyboard stop',
    async (kind) => {
      const bounds = vi
        .spyOn(HTMLElement.prototype, 'getBoundingClientRect')
        .mockReturnValue(new DOMRect(0, 0, 800, 240))
      try {
        render(
          <>
            <ChartTile
              title="Daily sessions"
              label="Daily sessions in October"
              kind={kind}
              data={[
                { day: 'Oct 1', sessions: 3 },
                { day: 'Oct 2', sessions: 7 },
              ]}
              xKey="day"
              series={[{ dataKey: 'sessions', name: 'Sessions' }]}
              empty="No sessions."
            />
            <ChartTile
              title="Daily prompts in October"
              kind={kind}
              data={[
                { day: 'Oct 1', prompts: 11 },
                { day: 'Oct 2', prompts: 23 },
              ]}
              xKey="day"
              series={[{ dataKey: 'prompts', name: 'Prompts' }]}
              empty="No prompts."
            />
          </>,
        )
        const charts = await screen.findAllByRole('application')
        expect(charts).toHaveLength(2)
        const sessions = screen.getByRole('table', { name: 'Daily sessions in October' })
        expect(within(sessions).getByRole('row', { name: 'Oct 1 3' })).toBeInTheDocument()
        expect(within(sessions).getByRole('row', { name: 'Oct 2 7' })).toBeInTheDocument()
        const prompts = screen.getByRole('table', { name: 'Daily prompts in October' })
        expect(within(prompts).getByRole('row', { name: 'Oct 1 11' })).toBeInTheDocument()
        expect(within(prompts).getByRole('row', { name: 'Oct 2 23' })).toBeInTheDocument()
        for (const chart of charts) {
          expect(chart).toHaveAccessibleDescription(/\S/)
        }
        const user = userEvent.setup()
        await user.tab()
        expect(charts[0]).toHaveFocus()
        expect.soft(charts[0]).toHaveAccessibleName(/sessions.*October/i)
        await user.tab()
        expect(charts[1]).toHaveFocus()
        expect.soft(charts[1]).toHaveAccessibleName(/prompts.*October/i)
      } finally {
        bounds.mockRestore()
      }
    },
  )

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

  it('keeps the footnote and the selected filter link on the new-look card', () => {
    document.documentElement.dataset.look = 'next'
    render(
      <KpiTiles
        label="Adoption"
        tiles={[
          {
            label: 'Sessions',
            value: '7,921',
            footnote: 'Claude Code',
            href: '/admin/adoption',
            current: true,
          },
        ]}
      />,
    )
    expect(screen.getByRole('link', { name: 'Sessions' })).toHaveAttribute('aria-current', 'true')
    expect(screen.getByText('Claude Code')).toBeInTheDocument()
  })

  it('says a change is better or worse by the metric’s own polarity, and neither without one', () => {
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
    expect(screen.getAllByText(/than before/)).toHaveLength(1)
    expect(screen.getByText(/worse than before/)).toHaveTextContent(/4 more/)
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
    expect(link).toHaveTextContent('Submissions to review')
    expect(screen.getAllByRole('link')).toHaveLength(1)
  })
})

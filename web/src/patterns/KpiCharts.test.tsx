import {
  createMemoryHistory,
  createRootRoute,
  createRouter,
  RouterProvider,
} from '@tanstack/react-router'
import { render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it } from 'vitest'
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
    const events = await screen.findByRole('link', { name: /Events/ })
    expect(events).toHaveAttribute('aria-current', 'true')
    const errors = screen.getByRole('link', { name: /Errors/ })
    expect(errors).not.toHaveAttribute('aria-current')
    await userEvent.click(errors)
    expect(history.location.search).toBe('?only_errors=1')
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

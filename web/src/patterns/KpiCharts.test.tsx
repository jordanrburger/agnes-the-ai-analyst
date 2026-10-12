import { render, screen, within } from '@testing-library/react'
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

  it('renders nothing without tiles', () => {
    const { container } = render(<KpiTiles label="Your activity" tiles={[]} />)
    expect(container).toBeEmptyDOMElement()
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

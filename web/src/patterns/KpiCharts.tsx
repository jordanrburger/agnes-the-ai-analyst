import { ChartPanel, StatCard, StatCardGrid } from '@keboola/design'
import {
  AreaChart,
  BarChart,
  LineChart,
  type ChartDatum,
  type ChartSeries,
} from '@keboola/design/charts'
import type { ReactNode } from 'react'
import { AppLink } from './AppLink'
import { StateView } from './StateView'
import './patterns.css'

export interface KpiTile {
  label: string
  value: ReactNode
  footnote?: ReactNode
  trend?: { direction: 'up' | 'down' | 'flat'; text: ReactNode }
  spark?: { data: ChartDatum[]; xKey: string; dataKey: string; name: string }
  href?: string
  current?: boolean
}

export interface KpiTilesProps {
  label: string
  tiles: KpiTile[]
  columns?: 2 | 3 | 4
}

export function KpiTiles({ label, tiles, columns }: KpiTilesProps) {
  if (tiles.length === 0) return null
  const perRow = columns ?? (Math.min(Math.max(tiles.length, 2), 4) as 2 | 3 | 4)
  return (
    <StatCardGrid className="kpi-tiles" role="group" aria-label={label} columns={perRow}>
      {tiles.map((tile) => {
        const card = (
          <StatCard key={tile.label}>
            <StatCard.Label className="kpi-tile__label">{tile.label}</StatCard.Label>
            <StatCard.Value>{tile.value}</StatCard.Value>
            {tile.trend ? (
              <StatCard.Trend direction={tile.trend.direction}>{tile.trend.text}</StatCard.Trend>
            ) : null}
            {tile.footnote ? <StatCard.Footnote>{tile.footnote}</StatCard.Footnote> : null}
            {tile.spark ? (
              <div className="kpi-spark" aria-hidden="true" inert>
                <AreaChart
                  data={tile.spark.data}
                  xKey={tile.spark.xKey}
                  series={[{ dataKey: tile.spark.dataKey, name: tile.spark.name, color: 1 }]}
                  height={72}
                  showGrid={false}
                  showYAxis={false}
                  showLegend={false}
                  showTooltip={false}
                />
              </div>
            ) : null}
          </StatCard>
        )
        if (tile.href === undefined) return card
        return (
          <AppLink
            key={tile.label}
            href={tile.href}
            className="kpi-tile-link"
            aria-current={tile.current ? 'true' : undefined}
          >
            {card}
          </AppLink>
        )
      })}
    </StatCardGrid>
  )
}

export type ChartKind = 'bar' | 'line' | 'area'

export interface ChartProps {
  kind: ChartKind
  data: ChartDatum[]
  xKey: string
  series: ChartSeries[]
  stacked?: boolean
  height?: number
  valueFormatter?: (value: number) => string
  empty: ReactNode
}

export function Chart({
  kind,
  data,
  xKey,
  series,
  stacked,
  height = 240,
  valueFormatter,
  empty,
}: ChartProps) {
  if (data.length === 0) return <StateView state="empty" message={empty} />
  const chrome = { data, xKey, series, height, valueFormatter, showLegend: series.length > 1 }
  if (kind === 'bar') return <BarChart {...chrome} stacked={stacked} />
  if (kind === 'area') return <AreaChart {...chrome} stacked={stacked} />
  return <LineChart {...chrome} />
}

export interface ChartTileProps extends ChartProps {
  title: ReactNode
  description?: ReactNode
  toolbar?: ReactNode
  footer?: ReactNode
}

export function ChartTile({ title, description, toolbar, footer, ...chart }: ChartTileProps) {
  return (
    <ChartPanel
      title={title}
      titleAs="h2"
      description={description}
      toolbar={toolbar}
      footer={footer}
    >
      <Chart {...chart} />
    </ChartPanel>
  )
}

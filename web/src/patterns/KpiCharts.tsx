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
import { useLookNext } from './look'
import { MetricCard, MetricCardGrid } from './MetricCard'
import { StateView } from './StateView'
import './patterns.css'

export interface KpiTile {
  label: string
  value: ReactNode
  footnote?: ReactNode
  trend?: { direction: 'up' | 'down' | 'flat'; text: ReactNode; goodWhen?: 'up' | 'down' }
  spark?: { data: ChartDatum[]; xKey: string; dataKey: string; name: string }
  href?: string
  current?: boolean
  valueLink?: { href: string; label: string }
}

export interface KpiTilesProps {
  label: string
  tiles: KpiTile[]
  columns?: 2 | 3 | 4
}

function trendTone(trend: NonNullable<KpiTile['trend']>): 'good' | 'bad' | 'neutral' {
  if (!trend.goodWhen || trend.direction === 'flat') return 'neutral'
  return trend.direction === trend.goodWhen ? 'good' : 'bad'
}

function sparkValues(spark: NonNullable<KpiTile['spark']>): number[] {
  return spark.data.map((row) => Number(row[spark.dataKey])).filter((v) => Number.isFinite(v))
}

function KpiCards({
  label,
  tiles,
  perRow,
}: {
  label: string
  tiles: KpiTile[]
  perRow: 2 | 3 | 4
}) {
  return (
    <MetricCardGrid label={label} columns={perRow} className="kpi-tiles">
      {tiles.map((tile) => (
        <MetricCard
          key={tile.label}
          label={tile.label}
          value={tile.value}
          href={tile.href ?? tile.valueLink?.href}
          linkLabel={tile.href ? undefined : tile.valueLink?.label}
          current={tile.current}
          delta={
            tile.trend
              ? {
                  movement: tile.trend.direction,
                  tone: trendTone(tile.trend),
                  text: tile.trend.text,
                }
              : undefined
          }
          spark={tile.spark ? sparkValues(tile.spark) : undefined}
          foot={
            tile.footnote ? <span className="metric-tile__note">{tile.footnote}</span> : undefined
          }
        />
      ))}
    </MetricCardGrid>
  )
}

export function KpiTiles({ label, tiles, columns }: KpiTilesProps) {
  const next = useLookNext()
  if (tiles.length === 0) return null
  const perRow = columns ?? (Math.min(Math.max(tiles.length, 2), 4) as 2 | 3 | 4)
  if (next) return <KpiCards label={label} tiles={tiles} perRow={perRow} />
  return (
    <StatCardGrid className="kpi-tiles" role="group" aria-label={label} columns={perRow}>
      {tiles.map((tile) => {
        const card = (
          <StatCard key={tile.label}>
            <StatCard.Label className="kpi-tile__label">{tile.label}</StatCard.Label>
            <StatCard.Value>
              {tile.valueLink ? (
                <AppLink href={tile.valueLink.href} aria-label={tile.valueLink.label}>
                  {tile.value}
                </AppLink>
              ) : (
                tile.value
              )}
            </StatCard.Value>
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

function ChartCard({ title, description, toolbar, footer, ...chart }: ChartTileProps) {
  return (
    <section className="chart-tile">
      <header className="chart-tile__head">
        <div className="chart-tile__titles">
          <h2 className="chart-tile__title">{title}</h2>
          {description && <p className="chart-tile__description">{description}</p>}
        </div>
        {toolbar && <div className="chart-tile__toolbar">{toolbar}</div>}
      </header>
      <div className="chart-tile__body">
        <Chart {...chart} />
      </div>
      {footer && <div className="chart-tile__foot">{footer}</div>}
    </section>
  )
}

export function ChartTile(props: ChartTileProps) {
  const next = useLookNext()
  if (next) return <ChartCard {...props} />
  const { title, description, toolbar, footer, ...chart } = props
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

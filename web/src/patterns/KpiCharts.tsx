import { ButtonInline, ChartPanel, StatCard, StatCardGrid } from '@keboola/design'
import type { ChartDatum, ChartSeries } from '@keboola/design/charts'
import { CatchBoundary } from '@tanstack/react-router'
import { lazy, Suspense, useId, type CSSProperties, type ReactNode } from 'react'
import { AppLink } from './AppLink'
import { useLookNext } from './look'
import { MetricCard, MetricCardGrid } from './MetricCard'
import { StateView } from './StateView'
import './patterns.css'

const loadCharts = () => import('@keboola/design/charts')
const AreaChart = lazy(() => loadCharts().then(({ AreaChart }) => ({ default: AreaChart })))
const BarChart = lazy(() => loadCharts().then(({ BarChart }) => ({ default: BarChart })))
const LineChart = lazy(() => loadCharts().then(({ LineChart }) => ({ default: LineChart })))
const chartResetKey = () => 'chart'
const SPARK_HEIGHT = 72

function SparkPlaceholder() {
  return <div aria-hidden="true" className="kpi-spark-placeholder" />
}

function ChartLoadFailed() {
  return (
    <StateView
      state="failed"
      message="Could not load the chart."
      action={
        <ButtonInline type="button" onClick={() => window.location.reload()}>
          Reload page
        </ButtonInline>
      }
    />
  )
}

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
                <CatchBoundary getResetKey={chartResetKey} errorComponent={SparkPlaceholder}>
                  <Suspense fallback={<SparkPlaceholder />}>
                    <AreaChart
                      data={tile.spark.data}
                      xKey={tile.spark.xKey}
                      series={[{ dataKey: tile.spark.dataKey, name: tile.spark.name, color: 1 }]}
                      height={SPARK_HEIGHT}
                      showGrid={false}
                      showYAxis={false}
                      showLegend={false}
                      showTooltip={false}
                    />
                  </Suspense>
                </CatchBoundary>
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
  label?: string
  labelledBy?: string
  data: ChartDatum[]
  xKey: string
  series: ChartSeries[]
  stacked?: boolean
  height?: number
  valueFormatter?: (value: number) => string
  empty: ReactNode
}

export function Chart({
  label,
  labelledBy,
  kind,
  data,
  xKey,
  series,
  stacked,
  height = 240,
  valueFormatter,
  empty,
}: ChartProps) {
  const descriptionId = useId()
  if (data.length === 0) return <StateView state="empty" message={empty} />
  const name =
    label ??
    `${series.map((item) => item.name ?? item.dataKey).join(', ')}: ${data[0]?.[xKey] ?? ''} – ${data[data.length - 1]?.[xKey] ?? ''}`
  const chrome = {
    data,
    xKey,
    series,
    height,
    valueFormatter,
    showLegend: series.length > 1,
    'aria-label': label || !labelledBy ? name : undefined,
    'aria-labelledby': label ? undefined : labelledBy,
    'aria-describedby': descriptionId,
  }
  const chartSize: CSSProperties = { minHeight: height }
  return (
    <>
      <div style={chartSize}>
        <CatchBoundary getResetKey={chartResetKey} errorComponent={ChartLoadFailed}>
          <Suspense fallback={<StateView state="loading" message="Loading chart…" />}>
            {kind === 'bar' ? (
              <BarChart {...chrome} stacked={stacked} />
            ) : kind === 'area' ? (
              <AreaChart {...chrome} stacked={stacked} />
            ) : (
              <LineChart {...chrome} />
            )}
          </Suspense>
        </CatchBoundary>
      </div>
      <p id={descriptionId} className="tw:sr-only">
        Chart values are available in the following data table.
      </p>
      <table
        className="tw:sr-only"
        aria-label={name}
        aria-labelledby={label ? undefined : labelledBy}
      >
        <thead>
          <tr>
            <th scope="col">Category</th>
            {series.map((item) => (
              <th scope="col" key={item.dataKey}>
                {item.name ?? item.dataKey}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {data.map((row, index) => (
            <tr key={index}>
              <th scope="row">{row[xKey]}</th>
              {series.map((item) => {
                const value = row[item.dataKey]
                return (
                  <td key={item.dataKey}>
                    {value == null || value === ''
                      ? '–'
                      : valueFormatter && Number.isFinite(Number(value))
                        ? valueFormatter(Number(value))
                        : value}
                  </td>
                )
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </>
  )
}

export interface ChartTileProps extends ChartProps {
  title: ReactNode
  description?: ReactNode
  toolbar?: ReactNode
  footer?: ReactNode
}

function ChartCard({ title, description, toolbar, footer, ...chart }: ChartTileProps) {
  const titleId = useId()
  return (
    <section className="chart-tile">
      <header className="chart-tile__head">
        <div className="chart-tile__titles">
          <h2 id={titleId} className="chart-tile__title">
            {title}
          </h2>
          {description && <p className="chart-tile__description">{description}</p>}
        </div>
        {toolbar && <div className="chart-tile__toolbar">{toolbar}</div>}
      </header>
      <div className="chart-tile__body">
        <Chart {...chart} labelledBy={titleId} />
      </div>
      {footer && <div className="chart-tile__foot">{footer}</div>}
    </section>
  )
}

export function ChartTile(props: ChartTileProps) {
  const titleId = useId()
  const next = useLookNext()
  if (next) return <ChartCard {...props} />
  const { title, description, toolbar, footer, ...chart } = props
  return (
    <ChartPanel
      title={<span id={titleId}>{title}</span>}
      titleAs="h2"
      description={description}
      toolbar={toolbar}
      footer={footer}
    >
      <Chart {...chart} labelledBy={titleId} />
    </ChartPanel>
  )
}

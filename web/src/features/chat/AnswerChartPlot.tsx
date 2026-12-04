import { AreaChart, BarChart, LineChart, PieChart } from '@keboola/design/charts'
import { formatNumber, formatPercent } from '../../patterns/numberFormat'
import type { AnswerChartSpec } from './chartSpec'
import { readableName } from './stepLabels'

const formatterOf = (unit: AnswerChartSpec['unit']) => (value: number) =>
  unit === 'percent'
    ? formatPercent(value / 100, { digits: 1 })
    : formatNumber(value, { compact: Math.abs(value) >= 10_000, digits: 1 })

export const AnswerChartPlot = ({ spec, height }: { spec: AnswerChartSpec; height: number }) => {
  const valueFormatter = formatterOf(spec.unit)
  const pivoted = spec.columns.length === 3
  const series = spec.series.map((key) => {
    const slot = spec.colors?.[key]
    return {
      dataKey: key,
      name: pivoted ? key : readableName(key),
      ...(slot === undefined ? {} : { color: ((slot % 5) + 1) as 1 | 2 | 3 | 4 | 5 }),
    }
  })
  const legend = spec.series.length > 1
  if (spec.kind === 'pie')
    return (
      <PieChart
        data={spec.data}
        nameKey={spec.xKey}
        dataKey={spec.series[0] ?? ''}
        innerRadius="58%"
        height={height}
        valueFormatter={valueFormatter}
      />
    )
  const common = {
    data: spec.data,
    xKey: spec.xKey,
    series,
    height,
    showLegend: legend,
    valueFormatter,
  }
  if (spec.kind === 'line') return <LineChart {...common} />
  if (spec.kind === 'area') return <AreaChart {...common} />
  return <BarChart {...common} stacked={spec.kind === 'stacked'} />
}

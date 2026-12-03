import { Button, Tooltip } from '@keboola/design'
import { AreaChart, BarChart, LineChart, PieChart } from '@keboola/design/charts'
import { ChartColumn, ChartLine, ChartPie, Copy, Download, Maximize2 } from '@keboola/design/icons'
import { memo, useState, type ReactNode } from 'react'
import { ChatCaption, ChatFigure } from '../../patterns'
import { DialogShell } from '../../patterns/DialogShell'
import { formatNumber, formatPercent } from '../../patterns/numberFormat'
import { pluralize } from '../../patterns/pluralize'
import { copyText } from '../../patterns/useCopy'
import { downloadText } from './AnswerDataTable'
import { tableCsv, tableTsv, type AnswerTable } from './answerTables'
import type { AnswerChartSpec } from './chartSpec'
import { readableName } from './stepLabels'

const HEIGHT = 260

const formatterOf = (unit: AnswerChartSpec['unit']) => (value: number) =>
  unit === 'percent'
    ? formatPercent(value / 100, { digits: 1 })
    : formatNumber(value, { compact: Math.abs(value) >= 10_000, digits: 1 })

const ICONS = {
  bar: <ChartColumn />,
  stacked: <ChartColumn />,
  line: <ChartLine />,
  area: <ChartLine />,
  pie: <ChartPie />,
} as const

const tableOf = (spec: AnswerChartSpec): AnswerTable => ({
  key: 'chart',
  columns: spec.columns,
  rows: spec.rows,
  truncated: false,
})

const fileName = (title: string) =>
  `${
    title
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, '-')
      .replace(/^-|-$/g, '') || 'agnes-chart'
  }.csv`

const Plot = ({ spec, height }: { spec: AnswerChartSpec; height: number }) => {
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

export const AnswerChart = memo(function AnswerChart({
  spec,
  meta,
  switcher,
  toolbar,
  height = HEIGHT,
  expandable = true,
}: {
  spec: AnswerChartSpec
  height?: number
  expandable?: boolean
  meta?: string | null
  switcher?: ReactNode
  toolbar?: ReactNode
}) {
  const [expanded, setExpanded] = useState(false)
  const title = spec.title || readableName(spec.series[0] ?? 'Chart')
  const points = spec.data.length
  const table = tableOf(spec)
  return (
    <ChatFigure
      label={title}
      toolbar={toolbar}
      caption={
        <ChatCaption
          icon={ICONS[spec.kind]}
          title={title}
          meta={
            meta !== undefined
              ? (meta ?? undefined)
              : spec.kind === 'pie'
                ? pluralize(points, 'slice', 'slices')
                : `${readableName(spec.xKey)} · ${pluralize(points, 'point', 'points')}`
          }
          actions={
            <>
              {switcher}
              {expandable && (
                <Tooltip tooltip="Expand" placement="top" triggerAsChild>
                  <Button
                    variant="invisible"
                    size="icon-xs"
                    aria-label={`Expand ${title}`}
                    onClick={() => setExpanded(true)}
                  >
                    <Maximize2 aria-hidden />
                  </Button>
                </Tooltip>
              )}
              <Tooltip tooltip="Copy data" placement="top" triggerAsChild>
                <Button
                  variant="invisible"
                  size="icon-xs"
                  aria-label="Copy data"
                  onClick={() =>
                    void copyText(tableTsv(table), {
                      copied: 'Data copied. It pastes as columns in Sheets and Excel.',
                    })
                  }
                >
                  <Copy aria-hidden />
                </Button>
              </Tooltip>
              <Tooltip tooltip="Download CSV" placement="top" triggerAsChild>
                <Button
                  variant="invisible"
                  size="icon-xs"
                  aria-label="Download CSV"
                  onClick={() => downloadText(fileName(title), tableCsv(table))}
                >
                  <Download aria-hidden />
                </Button>
              </Tooltip>
            </>
          }
        />
      }
    >
      <Plot spec={spec} height={height} />
      {expandable && (
        <DialogShell
          open={expanded}
          size="wide"
          title={title}
          onDismiss={() => setExpanded(false)}
          actions={null}
        >
          {expanded && <Plot spec={spec} height={420} />}
        </DialogShell>
      )}
    </ChatFigure>
  )
})

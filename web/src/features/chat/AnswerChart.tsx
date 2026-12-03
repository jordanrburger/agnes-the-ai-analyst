import { Button, ButtonInline, Tooltip } from '@keboola/design'
import { CatchBoundary } from '@tanstack/react-router'
import { ChartColumn, ChartLine, ChartPie, Copy, Download, Maximize2 } from '@keboola/design/icons'
import { lazy, memo, Suspense, useState, type ReactNode } from 'react'
import { ChatCaption, ChatFigure } from '../../patterns'
import { DialogShell } from '../../patterns/DialogShell'
import { StateView } from '../../patterns/StateView'
import { pluralize } from '../../patterns/pluralize'
import { copyText } from '../../patterns/useCopy'
import { downloadText } from './AnswerDataTable'
import { tableCsv, tableTsv, type AnswerTable } from './answerTables'
import type { AnswerChartSpec } from './chartSpec'
import { readableName } from './stepLabels'

const HEIGHT = 260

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

const Plot = lazy(() =>
  import('./AnswerChartPlot').then((module) => ({ default: module.AnswerChartPlot })),
)

const chartResetKey = () => 'answer-chart'
const ChartLoadFailed = () => (
  <StateView
    state="failed"
    message="The chart could not load."
    size="inline"
    action={
      <ButtonInline type="button" onClick={() => window.location.reload()}>
        Reload page
      </ButtonInline>
    }
  />
)

const ChartPlot = ({ spec, height }: { spec: AnswerChartSpec; height: number }) => (
  <div style={{ minHeight: height }}>
    <CatchBoundary getResetKey={chartResetKey} errorComponent={ChartLoadFailed}>
      <Suspense fallback={<StateView state="loading" message="Loading chart…" size="inline" />}>
        <Plot spec={spec} height={height} />
      </Suspense>
    </CatchBoundary>
  </div>
)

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
      <ChartPlot spec={spec} height={height} />
      {expandable && (
        <DialogShell
          open={expanded}
          size="wide"
          title={title}
          onDismiss={() => setExpanded(false)}
          actions={null}
        >
          {expanded && <ChartPlot spec={spec} height={420} />}
        </DialogShell>
      )}
    </ChatFigure>
  )
})

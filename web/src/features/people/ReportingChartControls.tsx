import { DisplayMenu } from '../../patterns/DisplayMenu'
import {
  OrgChartChip,
  OrgChartControls,
  OrgChartLegend,
  type OrgChartSwatch,
} from '../../patterns/OrgChart'
import { DEFAULT_LEVELS, MAX_LEVELS, MIN_LEVELS } from './chartLevels'

const LEGEND: readonly { swatch: OrgChartSwatch; label: string }[] = [
  { swatch: 'card', label: 'Person' },
  { swatch: 'accent', label: 'Agent' },
  { swatch: 'group', label: 'Agent-led unit' },
  { swatch: 'highlight', label: 'Start of this line' },
  { swatch: 'path', label: 'Your line' },
]

export function ReportingChartLegend() {
  return <OrgChartLegend items={LEGEND} />
}

export function StartChip({
  startLabel,
  fromTop,
  onTop,
}: {
  startLabel: string
  fromTop: boolean
  onTop: () => void
}) {
  return (
    <OrgChartChip
      label={`From: ${startLabel}`}
      clearLabel="Back to the top"
      onClear={fromTop ? onTop : undefined}
    />
  )
}

export function ReportingChartControls({
  startLabel,
  fromTop,
  show,
  levels,
  onTop,
  onExpandAll,
  onCollapseAll,
  onShow,
  onLevels,
}: {
  startLabel: string
  fromTop: boolean
  show: 'people' | 'agents'
  levels: number
  onTop: () => void
  onExpandAll: () => void
  onCollapseAll: () => void
  onShow: (show: 'people' | 'agents') => void
  onLevels: (levels: number) => void
}) {
  const choices = Array.from({ length: MAX_LEVELS - MIN_LEVELS + 1 }, (_, index) => {
    const value = MIN_LEVELS + index
    return { value: String(value), label: `${value} levels` }
  })
  return (
    <OrgChartControls
      chip={<StartChip startLabel={startLabel} fromTop={fromTop} onTop={onTop} />}
      onExpandAll={onExpandAll}
      onCollapseAll={onCollapseAll}
      display={
        <DisplayMenu
          fields={{
            label: 'Show',
            items: [{ key: 'agents', label: 'Agents' }],
            shown: show === 'agents' ? ['agents'] : [],
            onChange: (shown) => onShow(shown.includes('agents') ? 'agents' : 'people'),
          }}
          grouping={{
            label: 'Levels shown',
            items: choices,
            value: String(levels),
            onChange: (value) => onLevels(Number(value)),
          }}
          changed={show === 'agents' || levels !== DEFAULT_LEVELS}
          onReset={() => {
            onShow('people')
            onLevels(DEFAULT_LEVELS)
          }}
        />
      }
    />
  )
}

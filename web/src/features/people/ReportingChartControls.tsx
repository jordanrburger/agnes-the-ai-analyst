import { Button } from '@keboola/design'
import { DisplayMenu } from '../../patterns/DisplayMenu'
import { OrgChartChip, OrgChartControls } from '../../patterns/OrgChart'
import { DEFAULT_LEVELS, MAX_LEVELS, MIN_LEVELS } from './chartLevels'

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
  from,
  up,
  levels,
  onTop,
  onExpandAll,
  onCollapseAll,
  onLevels,
  onResetDisplay,
}: {
  startLabel: string
  from: boolean
  up?: { name: string; onUp: () => void }
  levels: number
  onTop: () => void
  onExpandAll: () => void
  onCollapseAll: () => void
  onLevels: (levels: number) => void
  onResetDisplay?: () => void
}) {
  const choices = Array.from({ length: MAX_LEVELS - MIN_LEVELS + 1 }, (_, index) => {
    const value = MIN_LEVELS + index
    return { value: String(value), label: `${value} levels` }
  })
  return (
    <OrgChartControls
      chip={
        <>
          {from && <StartChip startLabel={startLabel} fromTop onTop={onTop} />}
          {up && (
            <Button variant="invisible" size="small" onClick={up.onUp}>
              {`Up to ${up.name}`}
            </Button>
          )}
        </>
      }
      onExpandAll={onExpandAll}
      onCollapseAll={onCollapseAll}
      display={
        <DisplayMenu
          grouping={{
            label: 'Levels shown',
            items: choices,
            value: String(levels),
            onChange: (value) => onLevels(Number(value)),
          }}
          changed={levels !== DEFAULT_LEVELS}
          onReset={() => {
            if (onResetDisplay) {
              onResetDisplay()
              return
            }
            onLevels(DEFAULT_LEVELS)
          }}
        />
      }
    />
  )
}

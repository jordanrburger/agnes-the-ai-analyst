import { Button } from '@keboola/design'
import type { ReactNode } from 'react'
import { OrgChartChip, OrgChartControls } from '../../patterns/OrgChart'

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
  onTop,
  onExpandAll,
  onCollapseAll,
  display,
}: {
  display?: ReactNode
  startLabel: string
  from: boolean
  up?: { name: string; onUp: () => void }
  onTop: () => void
  onExpandAll: () => void
  onCollapseAll: () => void
}) {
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
      display={display}
    />
  )
}

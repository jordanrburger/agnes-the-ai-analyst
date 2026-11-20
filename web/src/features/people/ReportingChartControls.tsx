import { Button } from '@keboola/design'
import type { ReactNode } from 'react'
import { DisplayMenu } from '../../patterns/DisplayMenu'
import { OrgChartChip, OrgChartControls } from '../../patterns/OrgChart'
import { GroupLensPicker } from './GroupLensPicker'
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
  filter,
  accessGroup,
  levels,
  agents,
  onAgents,
  onTop,
  onExpandAll,
  onCollapseAll,
  onLevels,
  onResetDisplay,
}: {
  startLabel: string
  from: boolean
  up?: { name: string; onUp: () => void }
  filter?: ReactNode
  accessGroup?: { value?: string; onChange: (id: string | undefined) => void }
  levels: number
  agents: boolean
  onAgents?: (shown: boolean) => void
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
          {filter}
          {accessGroup && <GroupLensPicker {...accessGroup} />}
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
          fields={
            onAgents
              ? {
                  label: 'Show',
                  items: [{ key: 'agents', label: 'Agents' }],
                  shown: agents ? ['agents'] : [],
                  onChange: (shown) => onAgents(shown.includes('agents')),
                }
              : undefined
          }
          changed={levels !== DEFAULT_LEVELS || !agents}
          onReset={() => {
            if (onResetDisplay) {
              onResetDisplay()
              return
            }
            onLevels(DEFAULT_LEVELS)
            onAgents?.(true)
          }}
        />
      }
    />
  )
}

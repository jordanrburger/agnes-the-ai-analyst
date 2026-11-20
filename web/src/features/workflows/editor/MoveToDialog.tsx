import { Button } from '@keboola/design'
import { useState } from 'react'
import { ChoiceList } from '../../../patterns/ChoiceList'
import { DialogShell } from '../../../patterns/DialogShell'
import type { EditSlot } from '../types'
import type { MoveTarget } from './structure'

export function MoveToDialog({
  title,
  targets,
  onMove,
  onCancel,
}: {
  title: string
  targets: readonly MoveTarget[]
  onMove: (slot: EditSlot) => void
  onCancel: () => void
}) {
  const [chosen, setChosen] = useState(targets[0]?.id ?? '')
  const target = targets.find((entry) => entry.id === chosen)
  return (
    <DialogShell
      open
      title={`Move “${title}”`}
      onDismiss={onCancel}
      actions={
        <>
          <Button type="button" variant="invisible" onClick={onCancel}>
            Cancel
          </Button>
          <Button
            type="button"
            disabledReason={
              target
                ? undefined
                : targets.length > 0
                  ? 'Pick where it goes first.'
                  : 'There is nowhere else to move it.'
            }
            onClick={() => {
              if (target) onMove(target.slot)
            }}
          >
            Move here
          </Button>
        </>
      }
    >
      {targets.length > 0 ? (
        <>
          <p>Pick where it goes. The places are listed in the order the workflow runs them.</p>
          <ChoiceList
            label={`Where “${title}” goes`}
            items={targets.map((entry) => ({
              value: entry.id,
              title: entry.label,
              group: entry.group,
            }))}
            value={chosen}
            onChange={setChosen}
          />
        </>
      ) : (
        <p>There is nowhere else to move it: the workflow has no other place for a step.</p>
      )}
    </DialogShell>
  )
}

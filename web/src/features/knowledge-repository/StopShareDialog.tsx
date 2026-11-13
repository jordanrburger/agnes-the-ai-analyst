import { FormGroup, Label, Select } from '@keboola/design'
import { useState } from 'react'
import { ConfirmAction } from '../../patterns'
import type { Share } from './api'
import { principalName } from './format'

const EVERYONE = '__everyone__'

export function StopShareDialog({
  share,
  busy,
  error,
  onCancel,
  onConfirm,
}: {
  share: Share | null
  busy: boolean
  error?: string
  onCancel: () => void
  onConfirm: (person: string | null) => void
}) {
  const [target, setTarget] = useState(EVERYONE)
  const stopped = new Set((share?.stops ?? []).map((stop) => stop.principal ?? EVERYONE))
  const items = [
    { value: EVERYONE, label: 'Everyone it is shared with' },
    ...(share?.principals ?? [])
      .filter((p) => !stopped.has(p.principal))
      .map((p) => ({ value: p.principal, label: principalName(p) })),
  ]
  const cancel = () => {
    setTarget(EVERYONE)
    onCancel()
  }
  return (
    <ConfirmAction
      open={share !== null}
      title={`Stop sharing ${share?.glob ?? ''}?`}
      body="Their next read leaves it out, before your laptop syncs, and so do notes you add to it later. Only sharing again from your vault with scoutctl kb share undoes this. What they already read stays with them."
      confirmLabel="Stop sharing"
      busyLabel="Stopping…"
      busy={busy}
      error={error}
      onCancel={cancel}
      onConfirm={() => onConfirm(target === EVERYONE ? null : target)}
    >
      <FormGroup>
        <Label>Stop it for</Label>
        <Select
          aria-label="Stop it for"
          items={items}
          value={target}
          disabled={busy}
          onValueChange={(value) => value && setTarget(value)}
        />
      </FormGroup>
    </ConfirmAction>
  )
}

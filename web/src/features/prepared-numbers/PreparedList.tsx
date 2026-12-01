import { Button } from '@keboola/design'
import { useState } from 'react'
import { humanError } from '../../api/errorMessages'
import { AppLink, ConfirmAction, ListRow, StateView, Timestamp } from '../../patterns'
import { toast } from '../../patterns/toast'
import { stateText, type PreparedNumbersItem } from './api'

export interface PreparedListProps {
  items: PreparedNumbersItem[]
  onOff: (artifactId: string) => Promise<unknown>
  onChanged: () => void
}

export function PreparedList({ items, onOff, onChanged }: PreparedListProps) {
  if (!items.length)
    return (
      <StateView
        state="empty"
        message="No report keeps your numbers ready. Switch it on from the data menu of a report where each reader sees their own numbers."
      />
    )
  return (
    <div className="tw:flex tw:flex-col">
      {items.map((item) => (
        <PreparedRow key={item.artifact_id} item={item} onOff={onOff} onChanged={onChanged} />
      ))}
    </div>
  )
}

function PreparedRow({
  item,
  onOff,
  onChanged,
}: {
  item: PreparedNumbersItem
  onOff: (artifactId: string) => Promise<unknown>
  onChanged: () => void
}) {
  const [busy, setBusy] = useState(false)
  const off = async () => {
    setBusy(true)
    try {
      await onOff(item.artifact_id)
      toast.success('Stopped keeping your numbers ready')
      onChanged()
    } catch (e) {
      toast.error(humanError(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <ListRow
      interactive={false}
      actionReveal="hover"
      title={
        <AppLink href={`/artifacts/${encodeURIComponent(item.artifact_id)}`}>{item.title}</AppLink>
      }
      sub={
        <span className="tw:flex tw:flex-col tw:gap-1">
          <span>{stateText(item.state)}</span>
          {item.prepared_at ? (
            <span>
              Last prepared <Timestamp value={item.prepared_at} />
            </span>
          ) : null}
        </span>
      }
      action={
        <Button
          type="button"
          variant="secondary"
          size="small"
          disabled={busy}
          onClick={() => void off()}
        >
          Off
        </Button>
      }
    />
  )
}

export function OffForAll({
  disabled,
  onConfirm,
}: {
  disabled: boolean
  onConfirm: () => Promise<unknown>
}) {
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | undefined>()
  const confirm = async () => {
    setBusy(true)
    setError(undefined)
    try {
      await onConfirm()
      setOpen(false)
      toast.success('Stopped keeping your numbers ready for every report')
    } catch (e) {
      setError(humanError(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <>
      <Button
        type="button"
        variant="secondary"
        disabled={disabled}
        onClick={() => setOpen(true)}
      >
        Off for all
      </Button>
      <ConfirmAction
        open={open}
        title="Stop keeping your numbers ready for every report?"
        body="The numbers kept for you are deleted at once. You can switch it on again on each report."
        confirmLabel="Off for all"
        busyLabel="Switching off…"
        busy={busy}
        error={error}
        onCancel={() => setOpen(false)}
        onConfirm={() => void confirm()}
      />
    </>
  )
}

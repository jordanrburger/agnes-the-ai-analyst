import { Button } from '@keboola/design'
import { useState } from 'react'
import { humanError } from '../../api/errorMessages'
import { AppLink, ConfirmAction, ListRow, RowActions, StateView, Timestamp } from '../../patterns'
import { toast } from '../../patterns/toast'
import { stateText, type PreparedNumbersItem, type preparedNumbersApi } from './api'

type PreparedApi = ReturnType<typeof preparedNumbersApi>

export interface PreparedListProps {
  api: PreparedApi
  items: PreparedNumbersItem[]
  onChanged: () => void
}

export function PreparedList({ api, items, onChanged }: PreparedListProps) {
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
        <PreparedRow key={item.artifact_id} api={api} item={item} onChanged={onChanged} />
      ))}
    </div>
  )
}

function PreparedRow({
  api,
  item,
  onChanged,
}: {
  api: PreparedApi
  item: PreparedNumbersItem
  onChanged: () => void
}) {
  const [asking, setAsking] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | undefined>()
  const confirm = async () => {
    setBusy(true)
    setError(undefined)
    try {
      await api.off(item.artifact_id)
      setAsking(false)
      toast.success('Stopped keeping your numbers ready')
      onChanged()
    } catch (e) {
      setError(humanError(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <>
      <ListRow
        interactive={false}
        title={
          <AppLink href={`/artifacts/${encodeURIComponent(item.artifact_id)}`}>
            {item.title}
          </AppLink>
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
          <RowActions
            actions={[
              {
                label: 'Stop keeping ready',
                ariaLabel: `Stop keeping ${item.title} ready`,
                disabled: busy,
                onClick: () => setAsking(true),
              },
            ]}
          />
        }
      />
      <ConfirmAction
        open={asking}
        title={`Stop keeping your numbers of “${item.title}” ready?`}
        body="The numbers kept for you are deleted at once and nothing is prepared in the morning. You can switch it on again on the report."
        confirmLabel="Stop and delete"
        busyLabel="Switching off…"
        busy={busy}
        error={error}
        onCancel={() => setAsking(false)}
        onConfirm={() => void confirm()}
      />
    </>
  )
}

export function OffForAll({
  api,
  empty,
  onChanged,
}: {
  api: PreparedApi
  empty: boolean
  onChanged: () => void
}) {
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | undefined>()
  const confirm = async () => {
    setBusy(true)
    setError(undefined)
    try {
      await api.offForAll()
      setOpen(false)
      toast.success('Stopped keeping your numbers ready for every report')
      onChanged()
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
        disabled={empty}
        disabledReason={empty ? 'No report keeps your numbers ready' : undefined}
        onClick={() => setOpen(true)}
      >
        Stop for all reports
      </Button>
      <ConfirmAction
        open={open}
        title="Stop keeping your numbers ready for every report?"
        body="The numbers kept for you are deleted at once. You can switch it on again on each report."
        confirmLabel="Stop and delete"
        busyLabel="Switching off…"
        busy={busy}
        error={error}
        onCancel={() => setOpen(false)}
        onConfirm={() => void confirm()}
      />
    </>
  )
}

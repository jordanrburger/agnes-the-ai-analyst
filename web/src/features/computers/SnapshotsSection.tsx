import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { humanError } from '../../api/errorMessages'
import {
  ActivityList,
  ConfirmAction,
  StateView,
  type ActivityItem,
  activityText,
} from '../../patterns'
import { dateTime } from '../../patterns/moment'
import {
  COMPUTERS_KEY,
  computerKey,
  computersApi,
  screenProbeKey,
  snapshotsKey,
  type ComputerSnapshot,
} from './api'
import type { Computer } from './model'

export const SNAPSHOTS_EMPTY = 'No snapshots yet.'

export const RESTORE_BODY =
  'The computer and its home folder go back to how they were then, and it stays asleep until its next use. Changes made since are lost; your shared files and saved logins stay as they are.'

export function SnapshotsActions({ computer }: { computer: Computer }) {
  const client = useQueryClient()
  const take = useMutation({
    mutationFn: () => computersApi.takeSnapshot(computer.id),
    meta: { success: 'Snapshot taken' },
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: snapshotsKey(computer.id) })
    },
  })
  return (
    <Button disabled={take.isPending} onClick={() => take.mutate()}>
      {take.isPending ? 'Taking a snapshot…' : 'Take a snapshot'}
    </Button>
  )
}

export function SnapshotsSection({ computer }: { computer: Computer }) {
  const client = useQueryClient()
  const [restoring, setRestoring] = useState<ComputerSnapshot | null>(null)
  const snapshots = useQuery({
    queryKey: snapshotsKey(computer.id),
    queryFn: () => computersApi.snapshots(computer.id),
    retry: false,
  })
  const restore = useMutation({
    mutationFn: (snapshot: ComputerSnapshot) =>
      computersApi.restoreSnapshot(computer.id, snapshot.name),
    meta: { success: 'Snapshot restored', errorShownInline: true },
    onSuccess: (fresh) => {
      setRestoring(null)
      client.removeQueries({ queryKey: screenProbeKey(computer.id) })
      client.setQueryData(computerKey(computer.id), fresh)
      void client.invalidateQueries({ queryKey: COMPUTERS_KEY })
    },
  })
  const close = () => {
    restore.reset()
    setRestoring(null)
  }
  if (snapshots.isPending) return <StateView state="loading" message="Loading snapshots" />
  if (snapshots.isError)
    return (
      <StateView
        state="failed"
        message={`Could not list the snapshots. ${humanError(snapshots.error)}`}
        action={<Button onClick={() => void snapshots.refetch()}>Try again</Button>}
      />
    )
  const items = snapshots.data.map((snapshot): ActivityItem => ({
    id: snapshot.name,
    tone: 'stopped',
    title: snapshot.name,
    outcome: 'Saved',
    when: dateTime(snapshot.created_at),
    actions: [{ label: 'Restore', onClick: () => setRestoring(snapshot) }],
  }))
  return (
    <>
      {items.length === 0 ? (
        <StateView state="empty" message={SNAPSHOTS_EMPTY} />
      ) : (
        <ActivityList
          search={{ text: activityText, noun: { one: 'snapshot', other: 'snapshots' } }}
          label="Snapshots"
          layout="table"
          items={items}
          columns={['Snapshot', 'Kept', 'Taken']}
        />
      )}
      <ConfirmAction
        open={restoring !== null}
        title={`Restore ${restoring?.name ?? 'snapshot'}?`}
        body={RESTORE_BODY}
        confirmLabel="Restore"
        busyLabel="Restoring…"
        busy={restore.isPending}
        error={restore.error ? humanError(restore.error) : undefined}
        onCancel={close}
        onConfirm={() => restoring && restore.mutate(restoring)}
      />
    </>
  )
}

import { useMutation } from '@tanstack/react-query'
import { useState } from 'react'
import { humanError } from '../../api/errorMessages'
import { ApiError } from '../../api/errors'
import { ConfirmAction, type OverflowMenuItem } from '../../patterns'
import { toast } from '../../patterns/toast'
import type { AgentSchedulesApi } from './api'
import type { ScheduleRow } from './types'

export function useScheduleActions({
  slug,
  client,
  onChanged,
  onStarted,
}: {
  slug: string
  client: AgentSchedulesApi
  onChanged: () => void
  onStarted?: () => void
}) {
  const [removing, setRemoving] = useState<ScheduleRow | null>(null)
  const runNow = useMutation({
    mutationFn: (s: ScheduleRow) => client.runNow(slug, s.id),
    onSuccess: (_, s) => {
      toast(`Started “${s.name}”. It shows up under runs as it goes.`, 'success')
      onChanged()
      onStarted?.()
    },
    onError: (e: Error, s) =>
      toast(
        e instanceof ApiError && e.status === 409
          ? `“${s.name}” is already running.`
          : 'Could not start the run: ' + humanError(e),
        e instanceof ApiError && e.status === 409 ? 'warning' : 'error',
      ),
  })
  const toggle = useMutation({
    mutationFn: (s: ScheduleRow) => client.update(slug, s.id, { enabled: !s.enabled }),
    onSuccess: (_, s) => {
      toast(s.enabled ? `Paused “${s.name}”.` : `Resumed “${s.name}”.`, 'success')
      onChanged()
    },
    onError: (e: Error) => toast('Could not change the schedule: ' + humanError(e), 'error'),
  })
  const remove = useMutation({
    mutationFn: (s: ScheduleRow) => client.remove(slug, s.id),
    onSuccess: (_, s) => {
      toast(`Deleted “${s.name}”.`, 'success')
      onChanged()
    },
    onError: (e: Error) => toast('Could not delete the schedule: ' + humanError(e), 'error'),
  })
  const canRun = (s: ScheduleRow) =>
    s.enabled && s.last_run?.status !== 'running' && s.last_run?.status !== 'queued'
  const runPending = (s: ScheduleRow) => runNow.isPending && runNow.variables?.id === s.id
  const menu = (s: ScheduleRow): OverflowMenuItem[] => [
    { label: s.enabled ? 'Pause' : 'Resume', onSelect: () => toggle.mutate(s) },
    { label: 'Delete…', danger: true, onSelect: () => setRemoving(s) },
  ]
  const confirmRemove = (
    <ConfirmAction
      open={removing !== null}
      title={removing ? `Delete “${removing.name}”?` : 'Delete this schedule?'}
      body="It stops running. Past runs stay in the history."
      confirmLabel="Delete schedule"
      busy={remove.isPending}
      onCancel={() => setRemoving(null)}
      onConfirm={() => {
        if (removing) remove.mutate(removing)
        setRemoving(null)
      }}
    />
  )
  return { runNow, canRun, runPending, menu, confirmRemove }
}

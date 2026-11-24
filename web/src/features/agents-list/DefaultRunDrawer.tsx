import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { humanError } from '../../api/errorMessages'
import { ConfirmAction, SidePanel, StateView } from '../../patterns'
import { DialogHost } from '../../patterns/DialogShell'
import { toast } from '../../patterns/toast'
import type { AgentSchedulesApi } from '../agent-schedules/api'
import type { ScheduleRow } from '../agent-schedules/types'
import type { AgentsListApi } from './api'
import type { AgentIndexRow } from './model'
import { agentDisplayName } from './model'
import { RunDrawer } from './RunDrawer'
import { stopFailure } from './runStop'

const RUN_GONE = "We couldn't open that run. It may have been removed."
const LIVE_REFRESH_MS = 5_000
const isLive = (status: string | undefined) => status === 'queued' || status === 'running'

export function DefaultRunDrawer({
  agent,
  runId,
  brand,
  client,
  scheduleClient,
  schedules,
  isAdmin,
  onChanged,
  onClose,
}: {
  agent: AgentIndexRow
  runId: string | null
  brand: string
  client: AgentsListApi
  scheduleClient: AgentSchedulesApi
  schedules: ScheduleRow[]
  isAdmin: boolean
  onChanged: () => void
  onClose: () => void
}) {
  const slug = agent.slug ?? ''
  const run = useQuery({
    queryKey: ['agent-run', slug, runId],
    queryFn: () => client.run(slug, runId ?? ''),
    enabled: Boolean(runId && slug),
    retry: false,
    refetchInterval: (query) => (isLive(query.state.data?.status) ? LIVE_REFRESH_MS : false),
  })
  const queryClient = useQueryClient()
  const status = run.data?.status
  const seen = useRef<{ runId: string; status: string } | null>(null)
  useEffect(() => {
    if (!runId || !status) return
    const before = seen.current
    seen.current = { runId, status }
    if (before?.runId !== runId || before.status === status) return
    void queryClient.invalidateQueries({ queryKey: ['agent-run-transcript', slug, runId] })
  }, [queryClient, slug, runId, status])
  const failed = Boolean(runId) && (run.isLoadingError || !slug)
  useEffect(() => {
    if (!failed) return
    toast(RUN_GONE, 'error')
    onClose()
  }, [failed, onClose])
  const [host, setHost] = useState<HTMLElement | null>(null)
  const [stopping, setStopping] = useState<string | null>(null)
  const runNow = useMutation({
    mutationFn: (s: ScheduleRow) => scheduleClient.runNow(slug, s.id),
    onSuccess: (_, s) => {
      toast(`Started “${s.name}”. It shows up under Today as it goes.`, 'success')
      onChanged()
    },
    onError: (e: Error) => toast('Could not start the run: ' + humanError(e), 'error'),
  })
  const stop = useMutation({
    mutationFn: (id: string) => client.stopRun(id),
    onSuccess: () => {
      toast('Stopping the run. It ends at its next safe point.', 'success')
      onChanged()
      onClose()
    },
    onError: (e: Error) => {
      const failure = stopFailure(e)
      toast(failure.text, failure.kind)
      if (failure.finished) onChanged()
    },
  })
  const shown = runId && run.data ? run.data : null
  if (runId && slug && run.isPending)
    return (
      <SidePanel
        open
        size="wide"
        onOpenChange={(open) => !open && onClose()}
        title="Run"
        subtitle={agentDisplayName(agent, brand)}
      >
        <StateView state="loading" message="Loading run…" />
      </SidePanel>
    )
  return (
    <>
      <RunDrawer
        view={shown ? { mode: 'run', run: shown, siblings: [shown] } : null}
        onView={(next) => {
          if (!next) onClose()
        }}
        agent={agent}
        brand={brand}
        slug={slug}
        client={client}
        schedules={schedules}
        canEdit
        isAdmin={isAdmin}
        recipient={false}
        ownerName="you"
        escapeLocked={stopping !== null}
        onDialogHost={setHost}
        onRetry={(schedule) => runNow.mutate(schedule)}
        onStop={setStopping}
        onClose={onClose}
      />
      {stopping ? (
        <DialogHost host={shown ? host : null}>
          <ConfirmAction
            open
            title="Stop this run?"
            body="It ends at its next safe point."
            confirmLabel="Stop run"
            busy={stop.isPending}
            onCancel={() => setStopping(null)}
            onConfirm={() => {
              stop.mutate(stopping)
              setStopping(null)
            }}
          />
        </DialogHost>
      ) : null}
    </>
  )
}

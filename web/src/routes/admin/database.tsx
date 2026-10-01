import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useId, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ToastStack, useToasts } from '../../components/Toaster'
import { ConfirmAction, DetailPage } from '../../patterns'
import { StateView } from '../../patterns/StateView'
import { CloudUrlField } from '../../features/admin-database/CloudUrlField'
import { dbStateApi } from '../../features/admin-database/api'
import { migrateSection, rulesSection, statusSection } from '../../features/admin-database/sections'
import { isNotYetSupported, transitionLabel } from '../../features/admin-database/transitions'
import type { DbState } from '../../features/admin-database/types'

const SUBTITLE = (
  <>
    Application state lives in one of three places: a DuckDB file on the VM, a Postgres container
    running next to the app, or a managed cloud Postgres. Migrate between them from here. See{' '}
    <a href="/docs/postgres-cutover-runbook">the runbook</a> for operator detail.
  </>
)

const STATE_QUERY_KEY = ['db-state'] as const
const JOB_QUERY_KEY = (jobId: string) => ['db-job', jobId] as const

function pollIntervalMs(status: string | undefined): number | false {
  return status === 'pending' || status === 'running' ? 2000 : false
}

function isTerminal(status: string): boolean {
  return status === 'success' || status === 'failed' || status === 'cancelled'
}

function errorMessage(e: unknown): string {
  return e instanceof Error ? e.message : String(e)
}

export const Route = createFileRoute('/admin/database')({
  component: AdminDatabaseRoute,
})

function AdminDatabaseRoute() {
  const { api } = Route.useRouteContext()
  const client = useMemo(() => dbStateApi(api), [api])
  const queryClient = useQueryClient()
  const { toasts, toast } = useToasts()
  const cloudUrlFieldId = useId()

  const [confirmingTarget, setConfirmingTarget] = useState<string | null>(null)
  const [cloudUrl, setCloudUrl] = useState('')

  const stateQuery = useQuery({ queryKey: STATE_QUERY_KEY, queryFn: client.getState })

  const jobId = stateQuery.data?.current_job_id ?? null
  const jobQuery = useQuery({
    queryKey: JOB_QUERY_KEY(jobId ?? 'none'),
    queryFn: () => client.getJob(jobId as string),
    enabled: jobId !== null,
    refetchInterval: (query) => pollIntervalMs(query.state.data?.status),
  })

  useEffect(() => {
    if (jobQuery.data && isTerminal(jobQuery.data.status)) {
      void queryClient.invalidateQueries({ queryKey: STATE_QUERY_KEY })
    }
  }, [jobQuery.data, queryClient])

  const invalidateState = () => queryClient.invalidateQueries({ queryKey: STATE_QUERY_KEY })

  const migrate = useMutation({
    mutationFn: (target: string) =>
      client.migrate({ target, cloud_url: target === 'cloud' ? cloudUrl : undefined }),
    onSuccess: () => {
      toast('Migration queued', 'success')
      setConfirmingTarget(null)
      setCloudUrl('')
      return invalidateState()
    },
    onError: (e: Error) => toast('Failed to queue migration: ' + errorMessage(e), 'error'),
  })

  const cancel = useMutation({
    mutationFn: () => client.cancelJob(jobId as string),
    onSuccess: () => {
      toast('Cancellation requested', 'success')
      return queryClient.invalidateQueries({ queryKey: JOB_QUERY_KEY(jobId ?? 'none') })
    },
    onError: (e: Error) => toast('Failed to cancel: ' + errorMessage(e), 'error'),
  })

  const closeConfirm = () => {
    if (migrate.isPending) return
    setConfirmingTarget(null)
    setCloudUrl('')
  }

  const confirm = () => {
    if (!confirmingTarget) return
    if (confirmingTarget === 'cloud' && cloudUrl.trim() === '') {
      toast('Cloud Postgres connection URL is required', 'error')
      return
    }
    migrate.mutate(confirmingTarget)
  }

  return (
    <DetailPage<DbState>
      query={stateQuery}
      header={() => ({
        eyebrow: 'Administration · Server',
        title: 'Database backend',
        subtitle: SUBTITLE,
      })}
      aside={(state) => [statusSection(state)]}
      sections={(state) => [
        migrateSection(state, {
          job: jobQuery.data,
          cancelling: cancel.isPending,
          onTransitionClick: (target) => !isNotYetSupported(target) && setConfirmingTarget(target),
          onCancel: () => cancel.mutate(),
        }),
        rulesSection(),
      ]}
      loading={<StateView state="loading" message="Loading backend state…" />}
      failed={<StateView state="failed" message="Failed to load the database backend state." />}
      notFound={<StateView state="not_found" message="Not found." />}
    >
      <ConfirmAction
        open={confirmingTarget !== null}
        title={
          confirmingTarget && stateQuery.data
            ? `${transitionLabel(stateQuery.data.backend, confirmingTarget)}?`
            : ''
        }
        body={
          confirmingTarget && (
            <>
              This starts a background migration. The app restarts onto the new backend once it
              finishes; this cannot be undone.
              {confirmingTarget === 'cloud' && (
                <CloudUrlField id={cloudUrlFieldId} value={cloudUrl} onChange={setCloudUrl} />
              )}
            </>
          )
        }
        confirmLabel="Start migration"
        busyLabel="Queuing…"
        busy={migrate.isPending}
        onCancel={closeConfirm}
        onConfirm={confirm}
      />
      <ToastStack toasts={toasts} />
    </DetailPage>
  )
}

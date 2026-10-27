import { Checkbox } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../api/client'
import { ConfirmAction } from '../../patterns'
import { toast } from '../../patterns/toast'
import { workflowsApi } from './api'
import { isNotReady, workflowError } from './errors'
import { ALL_OF, LIST_KEY, READINESS_KEY } from './keys'
import { canResume, pauseReasonText, type WorkflowState } from './present'
import type { Disclosure, WorkflowReadiness, WorkflowShow } from './types'

export type Role = 'owner' | 'deputy' | 'none'

export function disclosuresOf(readiness: WorkflowReadiness | undefined): Disclosure[] {
  const required = (readiness?.disclosure as { acknowledgements_required?: unknown } | undefined)
    ?.acknowledgements_required
  if (!Array.isArray(required)) return []
  return required.flatMap((entry) => {
    const pair = entry as { pair_id?: unknown; text?: unknown }
    return typeof pair.pair_id === 'string' && typeof pair.text === 'string'
      ? [{ pair_id: pair.pair_id, text: pair.text }]
      : []
  })
}

export interface WorkflowControls {
  canActivate: boolean
  activateLabel: string
  activateBlockedReason: string | undefined
  activateChecking: boolean
  canDeactivate: boolean
  canPause: boolean
  canResume: boolean
  busy: boolean
  activate: () => void
  deactivate: () => void
  pause: () => void
  resume: () => void
  dialogs: ReactNode
}

export function useWorkflowControls(
  api: ApiClient,
  show: WorkflowShow | undefined,
  state: WorkflowState,
  role: Role,
): WorkflowControls {
  const client = useMemo(() => workflowsApi(api), [api])
  const queryClient = useQueryClient()
  const id = show?.artifact_id ?? ''
  const [activating, setActivating] = useState(false)
  const [deactivating, setDeactivating] = useState(false)
  const [acknowledged, setAcknowledged] = useState<ReadonlySet<string>>(new Set())
  const [problem, setProblem] = useState<string | undefined>()
  const latest = show?.versions[0]?.version_number ?? show?.version?.version_number ?? null

  const readiness = useQuery({
    queryKey: READINESS_KEY(id, false, latest),
    queryFn: () => client.readiness(id, false, latest),
    enabled: (activating || role === 'owner') && id !== '' && latest !== null,
  })
  const required = disclosuresOf(readiness.data)
  const blocking = readiness.data?.checks.find(
    (c) => (c.status === 'red' || c.status === 'unknown') && c.code !== 'disclosure_unacknowledged',
  )
  const watching = role === 'owner' && latest !== null
  const activateChecking = watching && readiness.isPending
  const activateBlockedReason = !watching
    ? undefined
    : readiness.isError
      ? 'Readiness could not be checked. Open the Readiness tab to try again.'
      : blocking
        ? `Not ready to activate: ${blocking.message}. See the Readiness tab.`
        : undefined

  const refresh = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: ALL_OF(id) }),
      queryClient.invalidateQueries({ queryKey: LIST_KEY }),
    ])

  const activate = useMutation({
    mutationFn: () => client.activate(id, latest as number, [...acknowledged]),
    onSuccess: (result) => {
      setActivating(false)
      setAcknowledged(new Set())
      setProblem(undefined)
      toast.success(`Version ${result.version_number} is active`)
      return refresh()
    },
    onError: (error: unknown) => {
      setProblem(workflowError(error))
      if (isNotReady(error))
        void queryClient.invalidateQueries({ queryKey: READINESS_KEY(id, false, latest) })
    },
  })
  const deactivate = useMutation({
    mutationFn: () => client.deactivate(id),
    onSuccess: () => {
      setDeactivating(false)
      toast.success('Deactivated. The saved versions are kept.')
      return refresh()
    },
    onError: (error: unknown) => {
      setDeactivating(false)
      toast.error(workflowError(error))
    },
  })
  const pause = useMutation({
    mutationFn: () => client.pause(id),
    onSuccess: () => {
      toast.success('Paused. Nothing is dispatched while it is paused.')
      return refresh()
    },
    onError: (error: unknown) => toast.error(workflowError(error)),
  })
  const resume = useMutation({
    mutationFn: () => client.resume(id),
    onSuccess: () => {
      toast.success('Resumed')
      return refresh()
    },
    onError: (error: unknown) => toast.error(workflowError(error)),
  })

  const isOwner = role === 'owner'
  const paused = state.kind === 'paused'
  const hasVersion = latest !== null
  const canActivate =
    isOwner &&
    hasVersion &&
    !paused &&
    (show?.active_version !== latest || show?.needs_reactivation === true)
  const canDeactivate = isOwner && show?.active_version != null
  const canPause = role !== 'none' && state.kind === 'active'
  const canResumeNow = canResume(state, show?.paused ? show.paused.reason : null, role)
  const allAcknowledged = required.every((pair) => acknowledged.has(pair.pair_id))

  const close = () => {
    setActivating(false)
    setProblem(undefined)
    setAcknowledged(new Set())
  }
  const dialogs = (
    <>
      <ConfirmAction
        open={activating}
        title={`Activate version ${latest ?? ''}?`}
        body="Activating records that you, as the owner, allow this version to run with your rights. A new version needs its own activation."
        confirmLabel={`Activate version ${latest ?? ''}`}
        busyLabel="Activating…"
        busy={activate.isPending}
        confirmDisabled={readiness.isPending || !allAcknowledged}
        tone="primary"
        error={problem}
        onCancel={close}
        onConfirm={() => activate.mutate()}
      >
        {required.length > 0 && (
          <fieldset className="tw:m-0 tw:flex tw:flex-col tw:gap-2 tw:border-0 tw:p-0">
            <legend className="tw:mb-1 tw:text-sm tw:font-semibold">
              Acknowledge where information goes
            </legend>
            {required.map((pair) => (
              <Checkbox
                key={pair.pair_id}
                checked={acknowledged.has(pair.pair_id)}
                onCheckedChange={(on) =>
                  setAcknowledged((current) => {
                    const next = new Set(current)
                    if (on === true) next.add(pair.pair_id)
                    else next.delete(pair.pair_id)
                    return next
                  })
                }
              >
                {pair.text}
              </Checkbox>
            ))}
          </fieldset>
        )}
      </ConfirmAction>
      <ConfirmAction
        open={deactivating}
        title="Deactivate this workflow?"
        body="Nothing runs until you activate a version again. Saved versions and the record of what already happened are kept."
        confirmLabel="Deactivate"
        busyLabel="Deactivating…"
        busy={deactivate.isPending}
        tone="danger"
        onCancel={() => setDeactivating(false)}
        onConfirm={() => deactivate.mutate()}
      />
    </>
  )

  return {
    canActivate,
    activateLabel:
      show?.active_version === latest
        ? `Activate version ${latest} again`
        : `Activate version ${latest}`,
    activateBlockedReason,
    activateChecking,
    canDeactivate,
    canPause,
    canResume: canResumeNow,
    busy: pause.isPending || resume.isPending,
    activate: () => setActivating(true),
    deactivate: () => setDeactivating(true),
    pause: () => pause.mutate(),
    resume: () => resume.mutate(),
    dialogs,
  }
}

export function pausedNote(show: WorkflowShow): string | null {
  if (!show.paused) return null
  const why = pauseReasonText(show.paused.reason)
  return why ? `Paused because ${why}.` : 'Paused.'
}

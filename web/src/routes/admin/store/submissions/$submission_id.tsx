import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ToastStack, useToasts } from '../../../../components/Toaster'
import { ConfirmAction, DetailPage } from '../../../../patterns'
import { StateView } from '../../../../patterns/StateView'
import { submissionDetailApi } from '../../../../features/store-submission-detail/api'
import {
  OverrideReason,
  isValidOverrideReason,
} from '../../../../features/store-submission-detail/OverrideReason'
import { PendingBanner } from '../../../../features/store-submission-detail/notes'
import {
  submissionHeader,
  type ConfirmTarget,
} from '../../../../features/store-submission-detail/header'
import {
  asideSections,
  helpNotes,
  mainSections,
} from '../../../../features/store-submission-detail/sections'
import { storeDisplayName } from '../../../../features/store-submissions/columns'

export const Route = createFileRoute('/admin/store/submissions/$submission_id')({
  component: StoreSubmissionDetailRoute,
})

function itemDeleteBody(kind: string): string {
  return `This upload is the whole ${kind}, so deleting it removes the ${kind} itself: its one submitted version, the bundle on disk, its votes and lint findings. It was never published and nobody has it installed, so no user loses anything. The submission record stays, under the Deleted filter. Nothing else can be undone.`
}

function StoreSubmissionDetailRoute() {
  const { submission_id } = Route.useParams()
  const navigate = Route.useNavigate()
  const { api, bootstrap } = Route.useRouteContext()
  const client = useMemo(() => submissionDetailApi(api), [api])
  const queryClient = useQueryClient()
  const { toasts, toast } = useToasts()

  const [overrideOpen, setOverrideOpen] = useState(false)
  const [overrideReason, setOverrideReason] = useState('')
  const [confirmTarget, setConfirmTarget] = useState<ConfirmTarget | null>(null)

  const queryKey = ['store-submission', submission_id] as const
  const query = useQuery({
    queryKey,
    queryFn: () => client.get(submission_id),
    refetchInterval: (q) => {
      const status = q.state.data?.sub.status
      return status === 'pending_inline' || status === 'pending_llm' ? 3000 : false
    },
  })

  useEffect(() => {
    if (query.data) {
      const sub = query.data.sub
      document.title = `${storeDisplayName(sub.name)} — Submission — ${bootstrap.instance.name}`
    }
  }, [query.data, bootstrap.instance.name])

  const invalidate = () => queryClient.invalidateQueries({ queryKey })

  const override = useMutation({
    mutationFn: (reason: string) => client.override(submission_id, reason),
    onSuccess: () => {
      toast('Submission approved', 'success')
      setOverrideOpen(false)
      setOverrideReason('')
      return invalidate()
    },
    onError: (e: Error) => toast('Override failed: ' + e.message, 'error'),
  })

  const rescan = useMutation({
    mutationFn: () => client.rescan(submission_id),
    onSuccess: () => {
      toast('Rescan started', 'success')
      setConfirmTarget(null)
      return invalidate()
    },
    onError: (e: Error) => toast('Rescan failed: ' + e.message, 'error'),
  })

  const retry = useMutation({
    mutationFn: () => client.retry(submission_id),
    onSuccess: () => {
      toast('Retry started', 'success')
      setConfirmTarget(null)
      return invalidate()
    },
    onError: (e: Error) => toast('Retry failed: ' + e.message, 'error'),
  })

  const remove = useMutation({
    mutationFn: () => client.remove(submission_id),
    onSuccess: () => {
      toast('Submission deleted', 'success')
      navigate({ to: '/admin/store/submissions' })
    },
    onError: (e: Error) => toast('Delete failed: ' + e.message, 'error'),
  })

  return (
    <DetailPage
      query={query}
      header={(d) =>
        submissionHeader(d, {
          openOverride: () => setOverrideOpen(true),
          confirm: setConfirmTarget,
        })
      }
      notes={(d) => (
        <>
          <PendingBanner sub={d.sub} reviewState={d.review_state} />
          {helpNotes(d)}
        </>
      )}
      sections={mainSections}
      aside={asideSections}
      loading={<StateView state="loading" message="Loading submission…" />}
      failed={<StateView state="failed" message="Failed to load this submission." />}
      notFound={<StateView state="not_found" message="This submission no longer exists." />}
    >
      <ConfirmAction
        open={overrideOpen}
        title="Override and approve?"
        body={<OverrideReason value={overrideReason} onChange={setOverrideReason} />}
        confirmLabel="Approve"
        busyLabel="Approving…"
        busy={override.isPending}
        tone="primary"
        onCancel={() => {
          setOverrideOpen(false)
          setOverrideReason('')
        }}
        onConfirm={() =>
          isValidOverrideReason(overrideReason) && override.mutate(overrideReason.trim())
        }
      />
      <ConfirmAction
        open={confirmTarget === 'rescan'}
        title="Rescan this submission?"
        body="Re-runs manifest, static-security, quality and LLM checks against the current bundle and ruleset."
        confirmLabel="Rescan"
        busyLabel="Starting…"
        busy={rescan.isPending}
        tone="primary"
        onCancel={() => setConfirmTarget(null)}
        onConfirm={() => rescan.mutate()}
      />
      <ConfirmAction
        open={confirmTarget === 'retry'}
        title="Retry the automated review?"
        body="Re-submits the bundle for LLM security review."
        confirmLabel="Retry"
        busyLabel="Starting…"
        busy={retry.isPending}
        tone="primary"
        onCancel={() => setConfirmTarget(null)}
        onConfirm={() => retry.mutate()}
      />
      {query.data && (
        <ConfirmAction
          open={confirmTarget === 'delete'}
          title={
            query.data.submission_delete_scope === 'item'
              ? `Delete "${storeDisplayName(query.data.sub.name) || 'this item'}" for everyone?`
              : 'Delete this submission record?'
          }
          body={
            query.data.submission_delete_scope === 'item'
              ? itemDeleteBody(query.data.sub.type || 'item')
              : 'The bundle is already gone, so only this queue row is removed. This cannot be undone.'
          }
          confirmLabel={
            query.data.submission_delete_scope === 'item' ? 'Delete for everyone' : 'Delete record'
          }
          busyLabel="Deleting…"
          busy={remove.isPending}
          tone="danger"
          onCancel={() => setConfirmTarget(null)}
          onConfirm={() => remove.mutate()}
        />
      )}
      <ToastStack toasts={toasts} />
    </DetailPage>
  )
}

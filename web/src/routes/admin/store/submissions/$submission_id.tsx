import { createFileRoute } from '@tanstack/react-router'
import { useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ToastStack, useToasts } from '../../../../components/Toaster'
import { ConfirmAction, DetailPage } from '../../../../patterns'
import { StateView } from '../../../../patterns/StateView'
import { submissionDetailApi } from '../../../../features/store-submission-detail/api'
import { PendingBanner } from '../../../../features/store-submission-detail/notes'
import { mainSections } from '../../../../features/store-submission-detail/sections'
import { storeDisplayName } from '../../../../features/store-submissions/columns'
import type { StoreSubmissionAdminItem } from '../../../../features/store-submission-detail/types'

export const Route = createFileRoute('/admin/store/submissions/$submission_id')({
  component: StoreSubmissionDetailRoute,
})

function canOverride(sub: StoreSubmissionAdminItem): boolean {
  return (
    ['blocked_inline', 'blocked_llm', 'review_error'].includes(sub.status) && Boolean(sub.entity_id)
  )
}
function canRescan(sub: StoreSubmissionAdminItem): boolean {
  return Boolean(sub.entity_id)
}
function canRetry(sub: StoreSubmissionAdminItem): boolean {
  return (
    ['review_error', 'blocked_llm', 'pending_llm', 'unpublished'].includes(sub.status) &&
    Boolean(sub.entity_id)
  )
}
function canDownloadBundle(sub: StoreSubmissionAdminItem): boolean {
  return Boolean(sub.entity_id) && !sub.bundle_purged_at
}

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
  const [confirmTarget, setConfirmTarget] = useState<'rescan' | 'retry' | 'delete' | null>(null)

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
      header={(d) => ({
        eyebrow: 'Store',
        title: `${storeDisplayName(d.sub.name)}${d.submission_version_no ? ` v${d.submission_version_no}` : ''}`,
        subtitle: <code className="subdet-code">{d.sub.id}</code>,
        back: { href: '/admin/store/submissions', label: 'Submissions' },
        actions: (
          <>
            {canOverride(d.sub) && (
              <button
                type="button"
                className="btn btn-primary btn-sm"
                title="Approve this submission despite its blocked verdict"
                onClick={() => setOverrideOpen(true)}
              >
                Override &amp; approve
              </button>
            )}
            {canRetry(d.sub) && (
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                title="Retry the automated LLM review"
                onClick={() => setConfirmTarget('retry')}
              >
                Retry review
              </button>
            )}
            {canRescan(d.sub) && (
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                title="Re-run review checks against current rules"
                onClick={() => setConfirmTarget('rescan')}
              >
                Rescan
              </button>
            )}
            {canDownloadBundle(d.sub) && (
              <a
                className="btn btn-secondary btn-sm"
                href={`/api/admin/store/submissions/${encodeURIComponent(d.sub.id)}/bundle.zip`}
                title="Download the on-disk bundle as a ZIP for forensic inspection. Audit-logged."
              >
                Download bundle
              </a>
            )}
            {(d.submission_delete_scope === 'item' || d.submission_delete_scope === 'record') && (
              <button
                type="button"
                className="btn btn-danger btn-sm"
                title={
                  d.submission_delete_scope === 'item'
                    ? 'This upload is the whole item, and nobody has it installed — deleting it removes the item and its bundle on disk.'
                    : 'Remove this queue row. The bundle is already gone, so there is nothing else to delete.'
                }
                onClick={() => setConfirmTarget('delete')}
              >
                {d.submission_delete_scope === 'item'
                  ? 'Delete this upload and its item'
                  : 'Delete submission record'}
              </button>
            )}
          </>
        ),
      })}
      notes={(d) => <PendingBanner sub={d.sub} guardrailsLlmReady={d.guardrails_llm_ready} />}
      sections={mainSections}
      loading={<StateView state="loading" message="Loading submission…" />}
      failed={<StateView state="failed" message="Failed to load this submission." />}
      notFound={<StateView state="not_found" message="This submission no longer exists." />}
    >
      <ConfirmAction
        open={overrideOpen}
        title="Override and approve?"
        body={
          <textarea
            className="subdet-reason"
            rows={3}
            placeholder="Reason for overriding the blocked verdict (required)"
            value={overrideReason}
            onChange={(e) => setOverrideReason(e.target.value)}
          />
        }
        confirmLabel="Approve"
        busyLabel="Approving…"
        busy={override.isPending}
        tone="primary"
        onCancel={() => {
          setOverrideOpen(false)
          setOverrideReason('')
        }}
        onConfirm={() =>
          overrideReason.trim().length >= 4 && override.mutate(overrideReason.trim())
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

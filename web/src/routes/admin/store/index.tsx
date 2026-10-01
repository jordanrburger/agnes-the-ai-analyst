import { createFileRoute } from '@tanstack/react-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { useAppToast } from '../../../components/Toaster'
import { ApiError } from '../../../api/errors'
import { IndexBody, IndexPage, type ViewState } from '../../../patterns'
import { storeModerationApi } from '../../../features/store-moderation/api'
import {
  SHARE_REQUEST_COLUMNS,
  shareRequestRowActions,
  VERIFICATION_REQUEST_COLUMNS,
  verificationRequestRowActions,
} from '../../../features/store-moderation/columns'
import type { ShareRequestItem } from '../../../features/store-moderation/types'

export const Route = createFileRoute('/admin/store/')({ component: StoreModerationRoute })

const QUERY_BASE = ['store-moderation'] as const

const approveTarget = (id: string) => 'approve:' + id
const rejectTarget = (id: string) => 'reject:' + id
const without = (targets: readonly string[], one: string) => {
  const at = targets.indexOf(one)
  return at < 0 ? targets : [...targets.slice(0, at), ...targets.slice(at + 1)]
}

function StoreModerationRoute() {
  const { api } = Route.useRouteContext()
  const client = useMemo(() => storeModerationApi(api), [api])
  const queryClient = useQueryClient()
  const toast = useAppToast()
  const [writing, setWriting] = useState<readonly string[]>([])
  const beginWrite = (target: string) => setWriting((current) => [...current, target])
  const endWrite = (target: string) => setWriting((current) => without(current, target))

  const submissionsTotal = useQuery({
    queryKey: [...QUERY_BASE, 'submissions-total'],
    queryFn: () => client.pendingSubmissionsTotal(),
  })
  const shareRequests = useQuery({
    queryKey: [...QUERY_BASE, 'share-requests'],
    queryFn: () => client.pendingShareRequests(),
    retry: false,
  })
  const verificationRequests = useQuery({
    queryKey: [...QUERY_BASE, 'verification-requests'],
    queryFn: () => client.verificationRequests(),
  })

  const invalidateShareRequests = () =>
    queryClient.invalidateQueries({ queryKey: [...QUERY_BASE, 'share-requests'] })

  const approve = useMutation({
    onMutate: (r: ShareRequestItem) => beginWrite(approveTarget(r.id)),
    onSettled: (_result, _error, r: ShareRequestItem) => endWrite(approveTarget(r.id)),
    mutationFn: (r: ShareRequestItem) => client.decideShareRequest(r.id, 'approve'),
    onSuccess: () => {
      toast('Share approved', 'success')
      return invalidateShareRequests()
    },
    onError: (e: Error) => toast('Could not approve this share: ' + e.message, 'error'),
  })
  const reject = useMutation({
    onMutate: (r: ShareRequestItem) => beginWrite(rejectTarget(r.id)),
    onSettled: (_result, _error, r: ShareRequestItem) => endWrite(rejectTarget(r.id)),
    mutationFn: (r: ShareRequestItem) => client.decideShareRequest(r.id, 'reject'),
    onSuccess: () => {
      toast('Share rejected', 'success')
      return invalidateShareRequests()
    },
    onError: (e: Error) => toast('Could not reject this share: ' + e.message, 'error'),
  })

  const shareRequestsUnavailable =
    shareRequests.error instanceof ApiError && shareRequests.error.status === 501

  const shareState: ViewState | 'ready' = shareRequests.isPending
    ? 'loading'
    : shareRequestsUnavailable
      ? 'blocked'
      : shareRequests.isError
        ? 'failed'
        : (shareRequests.data?.data.length ?? 0) === 0
          ? 'empty'
          : 'ready'

  const verificationDisabled = verificationRequests.data?.enabled === false
  const verificationState: ViewState | 'ready' = verificationRequests.isPending
    ? 'loading'
    : verificationRequests.isError
      ? 'failed'
      : verificationDisabled
        ? 'blocked'
        : (verificationRequests.data?.items.length ?? 0) === 0
          ? 'empty'
          : 'ready'

  const verificationItems = verificationRequests.data?.items
  const verificationTotal = verificationRequests.data?.total ?? 0
  const verificationMore =
    verificationItems && verificationTotal > verificationItems.length ? (
      <p className="mod-more">
        Showing the first {verificationItems.length} of {verificationTotal} requests — resolve some
        to reveal the rest.
      </p>
    ) : undefined

  return (
    <IndexPage
      header={{
        eyebrow: 'Moderation',
        title: 'Store moderation',
        subtitle:
          'Verification requests, submission review, and marketplace curation in one place.',
      }}
      intro={
        <div className="mod-summary">
          <a
            className="ds-card"
            href="/admin/store/submissions?status=blocked_inline,blocked_llm,review_error"
          >
            <h3 className="ds-card__title">Submission review queue</h3>{' '}
            <span className="mod-count">{submissionsTotal.data ?? 0}</span> submission(s) need
            review.
          </a>
          <a className="ds-card" href="/admin/marketplaces">
            <h3 className="ds-card__title">Curated marketplaces</h3> Register marketplace repos,
            sync them, and mark plugins system / disabled.
          </a>
        </div>
      }
      sections={
        <>
          <section className="index-section">
            <div className="apg-sechead">
              <h2 className="mod-section-title">Pending agent shares</h2>
            </div>
            {shareState === 'blocked' ? (
              <div className="empty-state">
                The agent-sharing approval queue requires a Postgres app-state backend. Not
                available on this instance.
              </div>
            ) : (
              <IndexBody
                columns={SHARE_REQUEST_COLUMNS}
                rows={shareRequests.data?.data}
                rowKey={(r) => r.id}
                state={shareState}
                tableClassName="ds-table"
                rowActions={(r) =>
                  shareRequestRowActions(
                    r,
                    approve.mutate,
                    reject.mutate,
                    writing.includes(approveTarget(r.id)),
                    writing.includes(rejectTarget(r.id)),
                  )
                }
                messages={{
                  loading: 'Loading…',
                  empty: 'No agent shares waiting on approval.',
                  failed: shareRequests.error
                    ? 'Failed to load: ' + shareRequests.error.message
                    : undefined,
                }}
              />
            )}
          </section>
          <section className="index-section">
            <div className="apg-sechead">
              <h2 className="mod-section-title">Verification requests</h2>
            </div>
            {verificationState === 'blocked' ? (
              <div className="empty-state">
                Verification is not enabled on this instance. Turn it on with{' '}
                <code>store.verification_enabled</code> to let authors request an organization
                review.
              </div>
            ) : (
              <IndexBody
                columns={VERIFICATION_REQUEST_COLUMNS}
                rows={verificationItems}
                rowKey={(e) => e.id}
                state={verificationState}
                tableClassName="ds-table"
                rowActions={verificationRequestRowActions}
                footer={verificationMore}
                messages={{
                  loading: 'Loading…',
                  empty: 'No verification requests waiting.',
                  failed: verificationRequests.error
                    ? 'Failed to load: ' + verificationRequests.error.message
                    : undefined,
                }}
              />
            )}
          </section>
        </>
      }
    />
  )
}

import { createFileRoute } from '@tanstack/react-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useMemo, useState } from 'react'
import { useAppToast } from '../../../components/Toaster'
import { ApiError } from '../../../api/errors'
import { IndexPage, IndexSection, StateView } from '../../../patterns'
import { SectionCard } from '../../../patterns/SectionCard'
import { storeModerationApi } from '../../../features/store-moderation/api'
import {
  SHARE_REQUEST_COLUMNS,
  shareRequestRowActions,
  VERIFICATION_REQUEST_COLUMNS,
  verificationRequestRowActions,
} from '../../../features/store-moderation/columns'
import { shareRowClassName } from '../../../features/store-moderation/target'
import type { ShareRequestItem } from '../../../features/store-moderation/types'

function validateSearch(raw: Record<string, unknown>): { share?: string } {
  return typeof raw.share === 'string' && raw.share !== '' ? { share: raw.share } : {}
}

export const Route = createFileRoute('/admin/store/')({
  validateSearch,
  component: StoreModerationRoute,
})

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
  const { share: targetId = '' } = Route.useSearch()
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

  const targetPresent =
    Boolean(targetId) && Boolean(shareRequests.data?.data.some((r) => r.id === targetId))
  const targetHandled = Boolean(targetId) && Boolean(shareRequests.data) && !targetPresent
  useEffect(() => {
    if (!targetPresent) return
    document
      .querySelector('.index-row--target, .index-card--target')
      ?.scrollIntoView?.({ block: 'center' })
  }, [targetPresent])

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
  const shareQuery = shareRequestsUnavailable
    ? { data: [], isPending: false, isError: false }
    : { ...shareRequests, data: shareRequests.data?.data }

  const verificationDisabled = verificationRequests.data?.enabled === false
  const verificationItems = verificationRequests.data?.items
  const verificationQuery = verificationDisabled
    ? { data: [], isPending: false, isError: false }
    : { ...verificationRequests, data: verificationItems }
  const verificationTotal = verificationRequests.data?.total ?? 0
  const verificationMore =
    verificationItems && verificationTotal > verificationItems.length ? (
      <p>
        Showing the first {verificationItems.length} of {verificationTotal} requests — resolve some
        to reveal the rest.
      </p>
    ) : undefined

  const submissionsCount = submissionsTotal.isPending ? (
    'Loading…'
  ) : submissionsTotal.isError ? (
    'Could not load the review count: ' + submissionsTotal.error.message
  ) : (
    <>
      <strong>{submissionsTotal.data}</strong> submission(s) need review.
    </>
  )

  return (
    <IndexPage
      header={{
        eyebrow: 'Moderation',
        title: 'Store moderation',
        subtitle:
          'Verification requests, submission review, and marketplace curation in one place.',
      }}
      intro={
        <div className="tw:mb-6 tw:grid tw:gap-4 tw:md:grid-cols-2">
          <SectionCard
            id="store-submission-queue"
            title="Submission review queue"
            actions={
              <a href="/admin/store/submissions?status=blocked_inline,blocked_llm,review_error">
                Open the review queue →
              </a>
            }
          >
            <p>{submissionsCount}</p>
          </SectionCard>
          <SectionCard
            id="store-curated-marketplaces"
            title="Curated marketplaces"
            actions={<a href="/admin/marketplaces">Open curated marketplaces →</a>}
          >
            <p>Register marketplace repos, sync them, and mark plugins system / disabled.</p>
          </SectionCard>
        </div>
      }
      sections={
        <>
          <IndexSection
            title="Pending agent shares"
            query={shareQuery}
            empty={
              shareRequestsUnavailable ? (
                <StateView
                  state="empty"
                  message="The agent-sharing approval queue requires a Postgres app-state backend. Not available on this instance."
                />
              ) : undefined
            }
            body={{
              columns: SHARE_REQUEST_COLUMNS,
              rowKey: (r) => r.id,
              rowClassName: (r) => shareRowClassName(r, targetId),
              tableClassName: 'ds-table',
              footer: targetHandled ? (
                <p>The share request you opened has already been decided.</p>
              ) : undefined,
              rowActions: (r) =>
                shareRequestRowActions(
                  r,
                  approve.mutate,
                  reject.mutate,
                  writing.includes(approveTarget(r.id)),
                  writing.includes(rejectTarget(r.id)),
                ),
              messages: {
                loading: 'Loading…',
                empty: 'No agent shares waiting on approval.',
                failed: shareRequests.error
                  ? 'Failed to load: ' + shareRequests.error.message
                  : undefined,
              },
            }}
          />
          <IndexSection
            title="Verification requests"
            query={verificationQuery}
            empty={
              verificationDisabled ? (
                <StateView
                  state="empty"
                  message={
                    <>
                      Verification is not enabled on this instance. Turn it on with{' '}
                      <code>store.verification_enabled</code> to let authors request an organization
                      review.
                    </>
                  }
                />
              ) : undefined
            }
            body={{
              columns: VERIFICATION_REQUEST_COLUMNS,
              rowKey: (e) => e.id,
              tableClassName: 'ds-table',
              rowActions: verificationRequestRowActions,
              footer: verificationMore,
              messages: {
                loading: 'Loading…',
                empty: 'No verification requests waiting.',
                failed: verificationRequests.error
                  ? 'Failed to load: ' + verificationRequests.error.message
                  : undefined,
              },
            }}
          />
        </>
      }
    />
  )
}

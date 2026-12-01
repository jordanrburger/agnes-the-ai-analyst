import { AppLink } from '../../../patterns/AppLink'
import { createFileRoute } from '@tanstack/react-router'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState, type ReactNode } from 'react'
import { toast } from '../../../patterns/toast'
import { listSearch, useUrlSearchTerm } from '../../../patterns/listState'
import { ApiError } from '../../../api/errors'
import {
  IndexBody,
  IndexCardLink,
  IndexPage,
  IndexSection,
  StateView,
  type Column,
} from '../../../patterns'
import { handoff } from '../../__root'
import { storeModerationApi } from '../../../features/store-moderation/api'
import {
  SHARE_REQUEST_COLUMNS,
  shareRequestRowActions,
  VERIFICATION_REQUEST_COLUMNS,
  verificationRequestRowActions,
} from '../../../features/store-moderation/columns'
import type { ShareRequestItem } from '../../../features/store-moderation/types'
import { humanError } from '../../../api/errorMessages'
import { useValidatedSearch } from '../../../useValidatedSearch'

const SHARES_PARAM = 'shares_q'
const REQUESTS_PARAM = 'requests_q'

interface StoreModerationSearch {
  shares_q?: string
  requests_q?: string
}

function validateSearch(raw: Record<string, unknown>): StoreModerationSearch {
  const shares = listSearch({ q: raw[SHARES_PARAM] }).q
  const requests = listSearch({ q: raw[REQUESTS_PARAM] }).q
  return { ...(shares ? { shares_q: shares } : {}), ...(requests ? { requests_q: requests } : {}) }
}

export const Route = createFileRoute('/admin/store/')({
  validateSearch,
  component: StoreModerationRoute,
})

interface HubLink {
  id: string
  href: string
  title: string
  description: string
  detail?: ReactNode
}

const HUB_COLUMNS: Column<HubLink>[] = [
  { id: 'title', header: 'Area', cell: (link) => <AppLink href={link.href}>{link.title}</AppLink> },
  { id: 'description', header: 'Description', cell: (link) => link.description },
]

const hubCard = (link: HubLink) => (
  <IndexCardLink
    href={link.href}
    title={link.title}
    description={link.description}
    detail={link.detail}
  />
)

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
  const [writing, setWriting] = useState<readonly string[]>([])
  const { shares_q: sharesQ, requests_q: requestsQ } = useValidatedSearch(Route)
  const sharesSearch = useUrlSearchTerm(SHARES_PARAM, { search: { q: sharesQ } })
  const requestsSearch = useUrlSearchTerm(REQUESTS_PARAM, { search: { q: requestsQ } })
  const beginWrite = (target: string) => setWriting((current) => [...current, target])
  const endWrite = (target: string) => setWriting((current) => without(current, target))

  const submissionsTotal = useQuery({
    queryKey: [...QUERY_BASE, 'submissions-total'],
    queryFn: () => client.pendingSubmissionsTotal(),
  })
  const shareRequests = useQuery({
    queryKey: [...QUERY_BASE, 'share-requests', sharesQ ?? ''],
    queryFn: () => client.pendingShareRequests(sharesQ),
    retry: false,
  })
  const verificationRequests = useQuery({
    queryKey: [...QUERY_BASE, 'verification-requests', requestsQ ?? ''],
    queryFn: () => client.verificationRequests(requestsQ),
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
    onError: (e: Error) => toast('Could not approve this share: ' + humanError(e), 'error'),
  })
  const reject = useMutation({
    onMutate: (r: ShareRequestItem) => beginWrite(rejectTarget(r.id)),
    onSettled: (_result, _error, r: ShareRequestItem) => endWrite(rejectTarget(r.id)),
    mutationFn: (r: ShareRequestItem) => client.decideShareRequest(r.id, 'reject'),
    onSuccess: () => {
      toast('Share rejected', 'success')
      return invalidateShareRequests()
    },
    onError: (e: Error) => toast('Could not reject this share: ' + humanError(e), 'error'),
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

  const submissionsDetail = submissionsTotal.isPending
    ? undefined
    : submissionsTotal.isError
      ? 'Could not load the review count: ' + submissionsTotal.error.message
      : `${submissionsTotal.data} submission(s) need review`
  const hubLinks: HubLink[] = [
    {
      id: 'store-submission-queue',
      href: '/admin/store/submissions?status=blocked_inline,blocked_llm,review_error',
      title: 'Submission review queue',
      description: 'Review store submissions that were blocked or failed the automated checks.',
      detail: submissionsDetail,
    },
    {
      id: 'store-curated-marketplaces',
      href: '/admin/marketplaces',
      title: 'Curated marketplaces',
      description: 'Register marketplace repos, sync them, and mark plugins system / disabled.',
    },
  ]

  return (
    <IndexPage
      header={{
        eyebrow: 'Moderation',
        title: 'Store moderation',
        subtitle:
          'Verification requests, submission review, and marketplace curation in one place.',
      }}
      intro={
        <IndexBody
          columns={HUB_COLUMNS}
          rows={hubLinks}
          rowKey={(link) => link.id}
          state="ready"
          view="cards"
          card={hubCard}
          onRowActivate={(link) => handoff.go(link.href)}
          messages={{ loading: 'Loading…', empty: 'No moderation areas.' }}
        />
      }
      sections={
        <>
          <IndexSection
            title="Pending agent shares"
            search={{
              label: 'Search pending agent shares',
              placeholder: 'Agent, description or person…',
              value: sharesSearch.term,
              onChange: sharesSearch.setTerm,
              server: true,
            }}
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
              tableClassName: 'ds-table',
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
            search={{
              label: 'Search verification requests',
              placeholder: 'Name, description or owner…',
              value: requestsSearch.term,
              onChange: requestsSearch.setTerm,
              server: true,
            }}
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

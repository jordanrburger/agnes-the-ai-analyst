import { Button, RadioGroup } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { ApiClient } from '../../api/client'
import { humanError } from '../../api/errorMessages'
import {
  AppLink,
  FactList,
  Note,
  StateView,
  Timestamp,
  byUrgency,
  type DetailPageProps,
  type DetailSection,
  type NoteItem,
} from '../../patterns'
import { ACCESS_REQUEST_CLOSED } from '../artifact-access/api'
import { toast } from '../../patterns/toast'
import { artifactDetailApi, KEYS, type AccessRequestDetail } from '../artifact-detail/api'
import { approveRefusal, requestWarning } from '../artifact-detail/requestOutcome'
import { REQUEST_ROLES, requestRoleLabel, SHARING_ROLES } from '../artifact-detail/shareTargets'
import type { SharingRole } from '../artifact-detail/sharing'

export interface AccessDecisionOptions {
  api: ApiClient
  requestId: string
  role: SharingRole
  intent: 'share' | 'decline'
}

function requesterName(request: AccessRequestDetail): string {
  return request.requester.name || request.requester.email || 'Someone'
}

function outcome(request: AccessRequestDetail): string {
  const name = requesterName(request)
  if (request.status === 'approved')
    return `Approved. ${name} can open it as ${requestRoleLabel(request.granted_level)}.`
  if (request.status === 'declined')
    return `The request was declined. ${name} was told once, without your name.`
  if (request.status === 'resolved') return `${name} already had access, so nothing was changed.`
  if (request.status === 'cancelled') return 'This request is no longer open.'
  return ''
}

export function useAccessDecisionPage({
  api,
  requestId,
  role,
  intent,
}: AccessDecisionOptions): DetailPageProps<AccessRequestDetail> {
  const client = artifactDetailApi(api)
  const queryClient = useQueryClient()
  const [level, setLevel] = useState<SharingRole>(role)
  const query = useQuery({
    queryKey: KEYS.accessRequest(requestId),
    queryFn: () => client.accessRequest(requestId),
    retry: false,
  })
  const decide = useMutation({
    mutationFn: (decision: 'approve' | 'decline') =>
      client.decideAccessRequest(requestId, decision, decision === 'approve' ? level : undefined),
    meta: { success: { inPlace: true } },
    onSuccess: (result, decision) => {
      if (result === null) toast.info(ACCESS_REQUEST_CLOSED)
      else
        toast.success(
          decision === 'decline'
            ? 'Request declined'
            : result.status === 'resolved'
              ? 'They already had access'
              : `Approved as ${requestRoleLabel(result.granted_level)}`,
        )
      void queryClient.invalidateQueries({ queryKey: KEYS.accessRequest(requestId) })
      if (query.data) {
        void queryClient.invalidateQueries({
          queryKey: KEYS.accessRequests(query.data.artifact_id),
        })
      }
    },
    onError: () => {
      void queryClient.invalidateQueries({ queryKey: KEYS.accessRequest(requestId) })
    },
  })
  const settingsHref = (request: AccessRequestDetail) =>
    `/artifacts/${request.artifact_id}#pd-access`
  const refusal = query.data ? approveRefusal(query.data) : undefined
  const share = (
    <Button
      key="share"
      variant={intent === 'share' ? 'primary' : 'secondary'}
      disabled={decide.isPending}
      disabledReason={decide.isPending ? 'Wait until the answer is saved.' : refusal}
      onClick={() => decide.mutate('approve')}
    >
      Approve
    </Button>
  )
  const decline = (
    <Button
      key="decline"
      variant={intent === 'decline' ? 'primary' : 'secondary'}
      disabled={decide.isPending}
      disabledReason={decide.isPending ? 'Wait until the answer is saved.' : undefined}
      onClick={() => decide.mutate('decline')}
    >
      Decline
    </Button>
  )
  return {
    query,
    loading: 'Loading access request…',
    notFound: (
      <StateView
        state="not_found"
        size="page"
        titleAs="h1"
        title="Access request not found"
        message="Only the artifact's owner or an administrator can answer it. Check that you are signed in with the account the email was sent to."
      />
    ),
    header: (request) => ({
      title: `${requesterName(request)} asks for access`,
      subtitle: (
        <>
          to <strong>{request.artifact_title || 'Untitled'}</strong> ·{' '}
          <Timestamp value={request.created_at} />
        </>
      ),
      back: { href: `/artifacts/${request.artifact_id}`, label: 'Back to the artifact' },
    }),
    notes: (request) => {
      if (request.status !== 'pending') return null
      const warning = requestWarning(request)
      const items: NoteItem[] = [
        ...(decide.error
          ? [
              {
                id: 'failed',
                tone: 'danger' as const,
                title: `Could not save the answer: ${humanError(decide.error)}`,
              },
            ]
          : []),
        ...(warning ? [{ id: 'live-data', tone: 'warn' as const, title: warning }] : []),
      ]
      return items.length > 0 ? (
        <Note role={decide.error ? 'alert' : 'status'} items={byUrgency(items)} />
      ) : null
    },
    sections: (request): DetailSection[] => [
      {
        id: 'request',
        title: 'Request',
        body: (
          <FactList
            facts={[
              { label: 'Name', value: request.requester.name || 'Not set' },
              { label: 'Email', value: request.requester.email || 'Not set' },
              { label: 'Message', value: request.message || 'No message' },
            ]}
          />
        ),
      },
      request.status === 'pending' && decide.data !== null
        ? {
            id: 'answer',
            title: 'Answer',
            description: 'Nothing changes until you choose. Their other access stays as it is.',
            body: (
              <div className="tw:flex tw:flex-col tw:gap-4 tw:text-sm">
                <RadioGroup<SharingRole>
                  value={level}
                  onValueChange={(value) => setLevel(value)}
                  variant="radio-block"
                  disabled={decide.isPending}
                  aria-label="Role"
                >
                  {SHARING_ROLES.filter((option) =>
                    REQUEST_ROLES.some((item) => item.value === option.value),
                  ).map((option) => (
                    <RadioGroup.Item
                      key={option.value}
                      value={option.value}
                      description={option.hint}
                    >
                      {option.label}
                    </RadioGroup.Item>
                  ))}
                </RadioGroup>
                <div className="tw:flex tw:flex-wrap tw:gap-2">
                  {intent === 'decline' ? [decline, share] : [share, decline]}
                </div>
                <AppLink href={settingsHref(request)}>Open sharing settings</AppLink>
              </div>
            ),
          }
        : {
            id: 'answer',
            title: 'Answered',
            body: (
              <div className="tw:flex tw:flex-col tw:gap-2 tw:text-sm">
                <p className="tw:m-0">{outcome(request) || ACCESS_REQUEST_CLOSED}</p>
                {request.decided_at && (
                  <p className="tw:m-0 tw:text-muted-foreground">
                    <Timestamp value={request.decided_at} />
                  </p>
                )}
                <AppLink href={settingsHref(request)}>Open sharing settings</AppLink>
              </div>
            ),
          },
    ],
  }
}

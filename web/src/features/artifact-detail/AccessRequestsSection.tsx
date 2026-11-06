import { Button } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { Note, Timestamp } from '../../patterns'
import { toast } from '../../patterns/toast'
import { KEYS, type AccessRequestItem, type ArtifactDetailApi } from './api'
import { humanError } from '../../api/errorMessages'

export interface AccessRequestsSectionProps {
  client: ArtifactDetailApi
  artifactId: string
  requests: AccessRequestItem[]
}

export function AccessRequestsSection({
  client,
  artifactId,
  requests,
}: AccessRequestsSectionProps) {
  const queryClient = useQueryClient()
  const decide = useMutation({
    mutationFn: (change: { id: string; decision: 'approve' | 'decline' }) =>
      client.decideAccessRequest(change.id, change.decision),
    onSuccess: (_result, change) => {
      toast.success(change.decision === 'approve' ? 'Approved as Reader' : 'Request declined')
      void queryClient.invalidateQueries({ queryKey: KEYS.accessRequests(artifactId) })
      void queryClient.invalidateQueries({ queryKey: KEYS.detail(artifactId) })
    },
  })
  return (
    <div className="tw:flex tw:flex-col tw:gap-3 tw:text-sm">
      {requests.map((request) => (
        <div key={request.id} className="tw:flex tw:flex-col tw:gap-1">
          <span>
            <span className="tw:font-semibold">
              {request.requester.name || request.requester.email}
            </span>
            {request.requester.name && request.requester.email && (
              <span className="tw:text-muted-foreground"> · {request.requester.email}</span>
            )}{' '}
            · <Timestamp value={request.created_at} />
          </span>
          {request.message && <p className="tw:m-0">{request.message}</p>}
          <div className="tw:flex tw:gap-2">
            <Button
              size="small"
              disabled={decide.isPending}
              onClick={() => decide.mutate({ id: request.id, decision: 'approve' })}
            >
              Approve as Reader
            </Button>
            <Button
              variant="secondary"
              size="small"
              disabled={decide.isPending}
              onClick={() => decide.mutate({ id: request.id, decision: 'decline' })}
            >
              Decline
            </Button>
          </div>
        </div>
      ))}
      {decide.error && (
        <Note tone="danger">Could not save the decision: {humanError(decide.error)}</Note>
      )}
    </div>
  )
}

import { Button, Select } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { ListRow, Note, Timestamp } from '../../patterns'
import { ACCESS_REQUEST_CLOSED } from '../artifact-access/api'
import { toast } from '../../patterns/toast'
import { KEYS, type AccessRequestItem, type ArtifactDetailApi } from './api'
import { humanError } from '../../api/errorMessages'
import { approveRefusal, requestNote } from './requestOutcome'
import { REQUEST_ROLES, requestRoleLabel } from './shareTargets'
import type { SharingRole } from './sharing'

export interface AccessRequestsSectionProps {
  client: ArtifactDetailApi
  artifactId: string
  requests: AccessRequestItem[]
  quickShare?: boolean
}

type Decision = { id: string; name: string; decision: 'approve' | 'decline'; level: SharingRole }

export function AccessRequestsSection({
  client,
  artifactId,
  requests,
  quickShare = false,
}: AccessRequestsSectionProps) {
  const queryClient = useQueryClient()
  const [roles, setRoles] = useState<Record<string, SharingRole>>({})
  const decide = useMutation({
    mutationFn: (change: Decision) =>
      client.decideAccessRequest(change.id, change.decision, quickShare ? change.level : undefined),
    onSuccess: (result, change) => {
      if (result === null) toast.info(ACCESS_REQUEST_CLOSED)
      else
        toast.success(
          result.status === 'resolved'
            ? `${change.name} already had access, so nothing was changed`
            : change.decision === 'approve'
              ? `Approved. ${change.name} can open it as ${requestRoleLabel(result.granted_level)}`
              : 'Request declined',
        )
      queryClient.setQueryData<AccessRequestItem[]>(KEYS.accessRequests(artifactId), (rows) =>
        rows?.filter((row) => row.id !== change.id),
      )
      void queryClient.invalidateQueries({ queryKey: KEYS.accessRequests(artifactId) })
      void queryClient.invalidateQueries({ queryKey: KEYS.detail(artifactId) })
      void queryClient.invalidateQueries({ queryKey: KEYS.share(artifactId) })
    },
  })
  return (
    <div className="tw:flex tw:flex-col tw:gap-2 tw:text-sm">
      {requests.map((request) => {
        const name = request.requester.name || request.requester.email || 'Someone'
        const level = roles[request.id] ?? 'read'
        return (
          <ListRow
            key={request.id}
            interactive={false}
            title={name}
            sub={
              <>
                {request.requester.name && request.requester.email
                  ? `${request.requester.email} · `
                  : ''}
                <Timestamp value={request.created_at} />
              </>
            }
            note={requestNote(request)}
            action={
              <div className="tw:flex tw:items-center tw:gap-2">
                {quickShare && (
                  <div className="tw:w-36">
                    <Select
                      aria-label={`Role for ${name}`}
                      items={REQUEST_ROLES.map((role) => ({
                        value: role.value,
                        label: role.label,
                      }))}
                      value={level}
                      disabled={decide.isPending}
                      onValueChange={(value) => {
                        if (value === 'read' || value === 'contribute' || value === 'manage')
                          setRoles((current) => ({ ...current, [request.id]: value }))
                      }}
                    />
                  </div>
                )}
                <Button
                  size="small"
                  disabled={decide.isPending}
                  disabledReason={
                    decide.isPending
                      ? 'Wait until the last answer is saved.'
                      : approveRefusal(request)
                  }
                  onClick={() =>
                    decide.mutate({ id: request.id, name, decision: 'approve', level })
                  }
                >
                  Approve
                </Button>
                <Button
                  variant="secondary"
                  size="small"
                  disabled={decide.isPending}
                  disabledReason={
                    decide.isPending ? 'Wait until the last answer is saved.' : undefined
                  }
                  onClick={() =>
                    decide.mutate({ id: request.id, name, decision: 'decline', level })
                  }
                >
                  Decline
                </Button>
              </div>
            }
          />
        )
      })}
      {decide.error && (
        <Note tone="danger">Could not save the answer: {humanError(decide.error)}</Note>
      )}
    </div>
  )
}

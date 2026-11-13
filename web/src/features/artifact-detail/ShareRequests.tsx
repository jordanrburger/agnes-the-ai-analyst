import { Button, Select } from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { humanError } from '../../api/errorMessages'
import { ListRow, Timestamp } from '../../patterns'
import { toast } from '../../patterns/toast'
import { KEYS, type AccessRequestItem, type ArtifactDetailApi } from './api'
import { REQUEST_ROLES, requestRoleLabel } from './shareTargets'
import type { SharingRole } from './sharing'

const UNDO_MS = 6000

type Pending = {
  request: AccessRequestItem
  decision: 'approve' | 'decline'
  level: SharingRole
  timer: ReturnType<typeof setTimeout>
  dismiss: () => void
}

const nameOf = (request: AccessRequestItem) =>
  request.requester.name || request.requester.email || 'Someone'

export function ShareRequests({
  client,
  artifactId,
}: {
  client: ArtifactDetailApi
  artifactId: string
}) {
  const queryClient = useQueryClient()
  const requests = useQuery({
    queryKey: KEYS.accessRequests(artifactId),
    queryFn: () => client.accessRequests(artifactId),
  })
  const [roles, setRoles] = useState<Record<string, SharingRole>>({})
  const [hidden, setHidden] = useState<Record<string, true>>({})
  const pending = useRef(new Map<string, Pending>())

  const send = (entry: Pending) => {
    pending.current.delete(entry.request.id)
    void client
      .decideAccessRequest(
        entry.request.id,
        entry.decision,
        entry.decision === 'approve' ? entry.level : undefined,
      )
      .then(
        () => {
          void queryClient.invalidateQueries({ queryKey: KEYS.accessRequests(artifactId) })
          void queryClient.invalidateQueries({ queryKey: KEYS.detail(artifactId) })
          void queryClient.invalidateQueries({ queryKey: KEYS.share(artifactId) })
          void queryClient.invalidateQueries({ queryKey: ['artifact-viewer', artifactId] })
          void queryClient.invalidateQueries({
            queryKey: ['share-dialog', 'state', 'artifact', artifactId],
          })
        },
        (error: unknown) => {
          setHidden(({ [entry.request.id]: _, ...rest }) => rest)
          toast.error(`Could not answer ${nameOf(entry.request)}: ${humanError(error)}`)
        },
      )
  }

  const sendRef = useRef(send)
  sendRef.current = send
  useEffect(() => {
    const open = pending.current
    return () => {
      for (const entry of open.values()) {
        clearTimeout(entry.timer)
        entry.dismiss()
        sendRef.current(entry)
      }
    }
  }, [])

  const answer = (request: AccessRequestItem, decision: 'approve' | 'decline') => {
    const level = roles[request.id] ?? 'read'
    const name = nameOf(request)
    setHidden((current) => ({ ...current, [request.id]: true }))
    const undo = () => {
      const entry = pending.current.get(request.id)
      if (!entry) return
      clearTimeout(entry.timer)
      pending.current.delete(request.id)
      setHidden(({ [request.id]: _, ...rest }) => rest)
    }
    const dismiss = toast.success(
      decision === 'approve'
        ? `Shared with ${name} as ${requestRoleLabel(level)}`
        : `Declined ${name}'s request`,
      { action: { label: 'Undo', onClick: undo }, timeout: UNDO_MS },
    )
    const entry: Pending = {
      request,
      decision,
      level,
      dismiss,
      timer: setTimeout(() => {
        const current = pending.current.get(request.id)
        if (current) send(current)
      }, UNDO_MS),
    }
    pending.current.set(request.id, entry)
  }

  const shown = (requests.data ?? []).filter((r) => r.status === 'pending' && !hidden[r.id])
  if (shown.length === 0) return null
  return (
    <section className="tw:flex tw:flex-col tw:gap-1" style={{ marginBottom: 20 }}>
      <h3
        className="tw:m-0 tw:text-xs tw:font-semibold"
        style={{ color: 'var(--ds-text-secondary)' }}
      >
        Waiting for access · {shown.length}
      </h3>
      <div className="tw:flex tw:flex-col tw:text-sm">
        {shown.map((request) => {
          const name = nameOf(request)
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
              note={request.message || undefined}
              action={
                <div className="tw:flex tw:items-center tw:gap-1">
                  <Select
                    aria-label={`Role for ${name}`}
                    items={REQUEST_ROLES.map((role) => ({ value: role.value, label: role.label }))}
                    value={roles[request.id] ?? 'read'}
                    onValueChange={(value) => {
                      if (value === 'read' || value === 'contribute' || value === 'manage')
                        setRoles((current) => ({ ...current, [request.id]: value }))
                    }}
                  />
                  <Button
                    variant="invisible"
                    size="small"
                    onClick={() => answer(request, 'decline')}
                  >
                    Decline
                  </Button>
                  <Button
                    variant="secondary"
                    size="small"
                    onClick={() => answer(request, 'approve')}
                  >
                    Share
                  </Button>
                </div>
              }
            />
          )
        })}
      </div>
    </section>
  )
}

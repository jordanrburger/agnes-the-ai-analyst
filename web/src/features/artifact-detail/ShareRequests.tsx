import { Button, Select } from '@keboola/design'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { humanError } from '../../api/errorMessages'
import { ListRow, ListSearch, Timestamp } from '../../patterns'
import { formatNumber } from '../../patterns/numberFormat'
import { matchesAllTerms, QUICK_FILTER_THRESHOLD } from '../../patterns/quickFilter'
import { ACCESS_REQUEST_CLOSED } from '../artifact-access/api'
import { toast } from '../../patterns/toast'
import type { LeadControls } from '../share-dialog/ShareDialog'
import { KEYS, type AccessRequestItem, type ArtifactDetailApi } from './api'
import { approveRefusal, requestNote } from './requestOutcome'
import { REQUEST_ROLES, requestRoleLabel } from './shareTargets'
import type { SharingRole } from './sharing'

export const UNDO_MS = 6000

type Decision = 'approve' | 'decline'

type Entry = {
  request: AccessRequestItem
  decision: Decision
  level: SharingRole
  dismiss: () => void
}

type Phase = { decision: Decision; level: SharingRole; sending: boolean }

const nameOf = (request: AccessRequestItem) =>
  request.requester.name || request.requester.email || 'Someone'

export function ShareRequests({
  client,
  artifactId,
  controls,
}: {
  client: ArtifactDetailApi
  artifactId: string
  controls?: LeadControls
}) {
  const queryClient = useQueryClient()
  const requests = useQuery({
    queryKey: KEYS.accessRequests(artifactId),
    queryFn: () => client.accessRequests(artifactId),
  })
  const context = useQuery({
    queryKey: KEYS.context(artifactId),
    queryFn: () => client.context(artifactId),
    staleTime: 60_000,
  })
  const quickShare = context.data?.quick_share_enabled === true
  const [roles, setRoles] = useState<Record<string, SharingRole>>({})
  const [phases, setPhases] = useState<Record<string, Phase>>({})
  const [hidden, setHidden] = useState<Record<string, true>>({})
  const [term, setTerm] = useState('')
  const pending = useRef(new Map<string, Entry>())
  const committed = useRef(new Map<string, Entry>())
  const mounted = useRef(true)

  const dropPhase = (id: string) => setPhases(({ [id]: _, ...rest }) => rest)
  const finish = (changed: boolean) => {
    if (mounted.current) void controls?.end(changed)
  }

  const commit = (id: string) => {
    const entry = pending.current.get(id)
    if (!entry) return
    pending.current.delete(id)
    committed.current.set(id, entry)
    const { request, decision, level } = entry
    const name = nameOf(request)
    setPhases((current) => ({ ...current, [id]: { decision, level, sending: true } }))
    void client
      .decideAccessRequest(id, decision, decision === 'approve' && quickShare ? level : undefined)
      .then(
        (result) => {
          if (result === null) {
            committed.current.delete(id)
            toast.info(ACCESS_REQUEST_CLOSED)
          } else
            toast.success(
              result.status === 'resolved'
                ? `${name} already had access, so nothing was changed`
                : decision === 'approve'
                  ? `Approved. ${name} can open it as ${requestRoleLabel(result.granted_level ?? level)}`
                  : `Declined ${name}'s request`,
            )
          setHidden((current) => ({ ...current, [id]: true }))
          dropPhase(id)
          void queryClient.invalidateQueries({ queryKey: KEYS.accessRequests(artifactId) })
          void queryClient.invalidateQueries({ queryKey: KEYS.detail(artifactId) })
          void queryClient.invalidateQueries({ queryKey: KEYS.share(artifactId) })
          void queryClient.invalidateQueries({ queryKey: ['artifact-viewer', artifactId] })
          finish(true)
        },
        (error: unknown) => {
          committed.current.delete(id)
          dropPhase(id)
          toast.error(`Could not answer ${name}. ${humanError(error)}`)
          void queryClient.invalidateQueries({ queryKey: KEYS.accessRequests(artifactId) })
          finish(true)
        },
      )
  }

  const undo = (id: string) => {
    const entry = pending.current.get(id)
    if (entry) {
      pending.current.delete(id)
      entry.dismiss()
      dropPhase(id)
      finish(false)
      return
    }
    const done = committed.current.get(id)
    if (!done) return
    const name = nameOf(done.request)
    toast.info(
      done.decision === 'approve'
        ? `Already saved, so it can't be undone here. Change ${name}'s access under People.`
        : `Already saved. ${name}'s request was declined.`,
    )
  }

  const commitRef = useRef(commit)
  commitRef.current = commit
  useEffect(() => {
    mounted.current = true
    const open = pending.current
    return () => {
      mounted.current = false
      for (const [id, entry] of [...open.entries()]) {
        commitRef.current(id)
        entry.dismiss()
      }
    }
  }, [])

  const answer = (request: AccessRequestItem, decision: Decision) => {
    if (pending.current.has(request.id) || phases[request.id]) return
    const level = quickShare ? (roles[request.id] ?? 'read') : 'read'
    const name = nameOf(request)
    const entry: Entry = { request, decision, level, dismiss: () => undefined }
    pending.current.set(request.id, entry)
    controls?.begin()
    setPhases((current) => ({ ...current, [request.id]: { decision, level, sending: false } }))
    entry.dismiss = toast(
      decision === 'approve' ? `Approving ${name}…` : `Declining ${name}'s request…`,
      '',
      {
        action: { label: 'Undo', onClick: () => undo(request.id) },
        timeout: UNDO_MS,
        onClose: () => commitRef.current(request.id),
      },
    )
  }

  if (context.isPending) return null
  if (requests.isError)
    return (
      <section className="tw:flex tw:items-center tw:gap-2 tw:text-sm" style={{ marginBottom: 20 }}>
        <span style={{ color: 'var(--ds-text-secondary)' }}>
          Requests for access could not be loaded.
        </span>
        <Button variant="invisible" size="small" onClick={() => void requests.refetch()}>
          Retry
        </Button>
      </section>
    )
  const pendingRows = (requests.data ?? []).filter((r) => r.status === 'pending' && !hidden[r.id])
  if (pendingRows.length === 0) return null
  const shown = term.trim()
    ? pendingRows.filter((r) => matchesAllTerms([nameOf(r), r.requester.email ?? ''], term))
    : pendingRows
  return (
    <section className="tw:flex tw:flex-col tw:gap-1" style={{ marginBottom: 20 }}>
      <h3
        className="tw:m-0 tw:text-xs tw:font-semibold"
        style={{ color: 'var(--ds-text-secondary)' }}
      >
        Waiting for access · {formatNumber(pendingRows.length)}
      </h3>
      {(pendingRows.length > QUICK_FILTER_THRESHOLD || term !== '') && (
        <ListSearch
          count={pendingRows.length}
          noun={{ one: 'request', other: 'requests' }}
          value={term}
          onChange={setTerm}
        />
      )}
      <div className="tw:flex tw:flex-col tw:text-sm">
        {shown.map((request) => {
          const name = nameOf(request)
          const phase = phases[request.id]
          if (phase)
            return (
              <ListRow
                key={request.id}
                interactive={false}
                muted
                title={name}
                sub={
                  phase.decision === 'approve'
                    ? `${requestRoleLabel(phase.level)} · Approving…`
                    : 'Declining…'
                }
                action={
                  phase.sending ? undefined : (
                    <Button
                      variant="invisible"
                      size="small"
                      aria-label={
                        phase.decision === 'approve'
                          ? `Undo approving ${name}'s request`
                          : `Undo declining ${name}'s request`
                      }
                      onClick={() => undo(request.id)}
                    >
                      Undo
                    </Button>
                  )
                }
              />
            )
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
                <div className="tw:flex tw:items-center tw:gap-1">
                  {quickShare && (
                    <Select
                      aria-label={`Role for ${name}`}
                      items={REQUEST_ROLES.map((role) => ({
                        value: role.value,
                        label: role.label,
                      }))}
                      value={roles[request.id] ?? 'read'}
                      onValueChange={(value) => {
                        if (value === 'read' || value === 'contribute' || value === 'manage')
                          setRoles((current) => ({ ...current, [request.id]: value }))
                      }}
                    />
                  )}
                  <Button
                    variant="invisible"
                    size="small"
                    aria-label={`Decline ${name}'s request`}
                    onClick={() => answer(request, 'decline')}
                  >
                    Decline
                  </Button>
                  <Button
                    variant="secondary"
                    size="small"
                    aria-label={`Approve ${name}'s request`}
                    disabledReason={approveRefusal(request)}
                    onClick={() => answer(request, 'approve')}
                  >
                    Approve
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

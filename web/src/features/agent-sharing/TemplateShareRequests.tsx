import { FormGroup, Button, Label, Textarea } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useEffect, useId, useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { ApiError, unwrap } from '../../api/errors'
import { AppLink, SidePanel } from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { DialogShell } from '../../patterns/DialogShell'
import { toast } from '../../patterns/toast'
import { adminAgentsApi } from '../admin-agents/api'
import { templatePageHref } from '../agents-list/templateModel'
import { SHARE_QUERY_KEY, useAgentInventory } from './api'
import { MemberNames } from './Members'
import {
  TEMPLATE_GETS,
  askedText,
  sharedWithParts,
  templateRequesterName as asker,
  type TemplateShareRequest,
} from './requests'
import { humanError } from '../../api/errorMessages'

export type { TemplateShareRequest } from './requests'

export const TEMPLATE_REQUESTS_KEY = [...SHARE_QUERY_KEY, 'template-requests'] as const

export function useTemplateShareRequests(api: ApiClient) {
  return useQuery({
    queryKey: TEMPLATE_REQUESTS_KEY,
    queryFn: async () => {
      const all: TemplateShareRequest[] = []
      for (;;) {
        const { data: page, response } = await api.GET('/api/admin/share-requests', {
          params: {
            query: { status: 'pending', resource_type: 'store_entity', skip: all.length },
          },
        })
        if (response.status === 501) return all
        if (!page) throw new Error('Could not load template share requests.')
        all.push(...page.data)
        if (page.data.length === 0 || page.total == null || all.length >= page.total) return all
      }
    },
  })
}

export function useWaitingRequestCount(
  client: ReturnType<typeof adminAgentsApi>,
  api: ApiClient,
): number | null | undefined {
  const inventory = useAgentInventory(client)
  const templates = useTemplateShareRequests(api)
  const agents = inventory.data?.pending_total
  return agents == null ? agents : agents + (templates.data?.length ?? 0)
}

const audience = (r: TemplateShareRequest) => r.requested_group_name || 'a group'

export function templateDecidedText(r: TemplateShareRequest, decision: 'approve' | 'reject') {
  return decision === 'approve'
    ? `Approved · ${audience(r)} can use the template ${r.resource_name}`
    : `Declined · ${audience(r)} does not get the template ${r.resource_name}`
}

export function templateRequestSentence(r: TemplateShareRequest): string {
  return `${asker(r)} wants to share the template ${r.resource_name} with ${audience(r)}`
}

function useTemplateDecision(
  api: ApiClient,
  onDecided?: (id: string, decision: 'approve' | 'reject') => void,
) {
  const queryClient = useQueryClient()
  return useMutation({
    mutationFn: ({
      request,
      decision,
      note,
    }: {
      request: TemplateShareRequest
      decision: 'approve' | 'reject'
      note: string
    }) =>
      unwrap(
        api.PATCH('/api/admin/share-requests/{request_id}', {
          params: { path: { request_id: request.id } },
          body: { decision, ...(note ? { note } : {}) },
        }),
      ),
    onSuccess: (_, { request, decision }) => {
      const result =
        decision === 'approve'
          ? `${audience(request)} can now use the template ${request.resource_name}.`
          : 'Declined.'
      toast(
        request.requested_by_deleted ? result : `${result} ${asker(request)} gets a notification.`,
        'success',
      )
      onDecided?.(request.id, decision)
      return queryClient.invalidateQueries({ queryKey: SHARE_QUERY_KEY })
    },
    onError: (error: Error) => {
      if (error instanceof ApiError && (error.status === 404 || error.status === 409)) {
        toast(
          error.status === 404
            ? 'That request was already decided or withdrawn.'
            : humanError(error),
          'error',
        )
        return queryClient.invalidateQueries({ queryKey: SHARE_QUERY_KEY })
      }
      toast(`Could not save the decision: ${humanError(error)} Nothing was changed.`, 'error')
    },
  })
}

function DeclineDialog({
  request,
  busy,
  onCancel,
  onDecline,
}: {
  request: TemplateShareRequest | null
  busy: boolean
  onCancel: () => void
  onDecline: (note: string) => void
}) {
  const reasonId = useId()
  const [reason, setReason] = useState('')
  useEffect(() => {
    if (request === null) setReason('')
  }, [request])
  return (
    <DialogShell
      open={request !== null}
      title={request ? `Decline sharing ${request.resource_name}?` : ''}
      body={
        request && !request.requested_by_deleted ? `${asker(request)} sees your reason.` : undefined
      }
      initialFocusId={reasonId}
      onDismiss={onCancel}
      actions={
        <>
          <Button variant="invisible" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          <Button variant="danger" disabled={busy} onClick={() => onDecline(reason.trim())}>
            {busy ? 'Declining…' : 'Decline'}
          </Button>
        </>
      }
    >
      <FormGroup>
        <Label htmlFor={reasonId}>Reason (optional)</Label>
        <Textarea
          id={reasonId}
          minRows={2}
          maxRows={4}
          maxLength={500}
          value={reason}
          onValueChange={setReason}
        />
      </FormGroup>
    </DialogShell>
  )
}

export function TemplateRequestActions({
  api,
  request,
  onDecided,
}: {
  api: ApiClient
  request: TemplateShareRequest
  onDecided?: (id: string, decision: 'approve' | 'reject') => void
}) {
  const decision = useTemplateDecision(api, onDecided)
  const [declining, setDeclining] = useState(false)
  return (
    <>
      <span className="agents-template-request__actions">
        <Button
          variant="secondary"
          size="small"
          disabled={decision.isPending}
          onClick={() => setDeclining(true)}
        >
          Decline…
        </Button>
        <Button
          variant="primary"
          size="small"
          disabled={decision.isPending}
          onClick={() => decision.mutate({ request, decision: 'approve', note: '' })}
        >
          Approve
        </Button>
      </span>
      <DeclineDialog
        request={declining ? request : null}
        busy={decision.isPending}
        onCancel={() => setDeclining(false)}
        onDecline={(note) =>
          decision.mutate(
            { request, decision: 'reject', note },
            { onSettled: () => setDeclining(false) },
          )
        }
      />
    </>
  )
}

export function TemplateRequestCard({
  api,
  request,
  onDecided,
  level = 2,
}: {
  api: ApiClient
  request: TemplateShareRequest
  onDecided?: (id: string, decision: 'approve' | 'reject') => void
  level?: 2 | 3
}) {
  const Heading = level === 2 ? 'h2' : 'h3'
  const age = request.created_at ? askedText(request, Date.now()) : null
  return (
    <div className="agents-template-request" id={`request-${request.id}`}>
      <div className="agents-template-request__head">
        <AgentAvatar seed={request.resource_id} size={28} flat />
        <Heading>{templateRequestSentence(request)}</Heading>
      </div>
      {request.resource_description ? (
        <p className="agents-template-request__lead">{request.resource_description}</p>
      ) : null}
      <p className="agents-template-request__meta">
        {age ? `Asked ${age} · ` : ''}
        <AppLink href={templatePageHref(request.resource_id)}>Open the template</AppLink>
      </p>
      <TemplateRequestActions api={api} request={request} onDecided={onDecided} />
    </div>
  )
}

export function TemplateRequestReview({
  api,
  request,
  onClose,
}: {
  api: ApiClient
  request: TemplateShareRequest | null
  onClose: () => void
}) {
  const decision = useTemplateDecision(api, () => onClose())
  const client = useMemo(() => adminAgentsApi(api), [api])
  const [declining, setDeclining] = useState(false)
  const age = request?.created_at ? askedText(request, Date.now()) : null
  const shared = request ? sharedWithParts({ template: request }) : null
  return (
    <SidePanel
      open={request !== null}
      onOpenChange={(open) => !open && onClose()}
      lockEscape={declining}
      flush
      lead={request ? <AgentAvatar seed={request.resource_id} size={40} flat /> : undefined}
      title={request?.resource_name ?? ''}
      subtitle={
        request && (
          <span className="rd-by">
            <b>{asker(request)}</b> wants to share the template with <b>{audience(request)}</b>
            {age ? `\u00a0·\u00a0asked ${age}` : ''}
          </span>
        )
      }
      footer={
        request && (
          <div className="rv-footer">
            {!request.requested_by_deleted && (
              <span className="rv-footer__note">{asker(request)} is notified either way.</span>
            )}
            <div className="rv-footer__buttons">
              <Button
                type="button"
                variant="secondary"
                disabled={decision.isPending}
                onClick={() => setDeclining(true)}
              >
                Decline…
              </Button>
              <Button
                type="button"
                variant="primary"
                disabled={decision.isPending}
                onClick={() => decision.mutate({ request, decision: 'approve', note: '' })}
              >
                Approve
              </Button>
            </div>
          </div>
        )
      }
    >
      {request && shared && (
        <div>
          {request.resource_description ? (
            <p className="agents-template-request__lead">{request.resource_description}</p>
          ) : null}
          <dl className="agents-template-request__facts">
            <dt>Shared with</dt>
            <dd>
              {[shared.group, shared.people].filter(Boolean).join(' · ')}
              {request.is_everyone ? null : (
                <MemberNames
                  client={client}
                  groupId={request.requested_group_id}
                  ownerId={request.requested_by}
                />
              )}
            </dd>
            <dt>What they get</dt>
            <dd>{TEMPLATE_GETS}</dd>
          </dl>
          <p className="agents-template-request__meta">
            <AppLink href={templatePageHref(request.resource_id)}>Open the template</AppLink>
          </p>
        </div>
      )}
      <DeclineDialog
        request={declining ? request : null}
        busy={decision.isPending}
        onCancel={() => setDeclining(false)}
        onDecline={(note) =>
          request &&
          decision.mutate(
            { request, decision: 'reject', note },
            { onSettled: () => setDeclining(false) },
          )
        }
      />
    </SidePanel>
  )
}

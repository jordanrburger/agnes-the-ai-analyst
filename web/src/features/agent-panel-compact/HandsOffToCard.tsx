import { CheckIcon, PlusIcon, XIcon } from '@keboola/design/icons'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { IconButton, ListRow, StateView } from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { STATUS_WORDS } from '../../patterns/statusWords'
import { toast } from '../../patterns/toast'
import { handoffKeys } from '../agent-handoffs/api'
import { agentHref } from '../agent-handoffs/chainStatus'
import {
  handoffPermissionKeys,
  ownerMeta,
  type HandoffCandidate,
  type HandoffPermissionsApi,
} from '../agent-handoffs/permissionsApi'
import { CardFailed } from './CardFailed'
import { HandoffPickerDialog } from './HandoffPickerDialog'
import { REFRESH_MS } from './model'
import { PanelCard } from './PanelCard'

const WAITING = STATUS_WORDS['needs-you']

const ownerLine = (owner: string | null | undefined) => ownerMeta(owner) ?? 'Yours'

export function HandsOffToCard({
  api,
  agentId,
  agentName,
  manage,
}: {
  api: HandoffPermissionsApi
  agentId: string
  agentName: string
  manage: boolean
}) {
  const queryClient = useQueryClient()
  const [picking, setPicking] = useState(false)
  const [error, setError] = useState('')
  const query = useQuery({
    queryKey: handoffPermissionKeys.forAgent(agentId),
    queryFn: () => api.forAgent(agentId),
    refetchInterval: REFRESH_MS,
    retry: false,
    meta: { errorShownInline: true },
  })
  const refresh = () => {
    void queryClient.invalidateQueries({ queryKey: handoffPermissionKeys.all })
    void queryClient.invalidateQueries({ queryKey: handoffKeys.all })
  }
  const failed = () => setError('That didn’t work. Try again.')
  const revoke = useMutation({
    mutationFn: ({ toAgentId }: { toAgentId: string; toAgent: string }) =>
      api.revokePair(agentId, toAgentId),
    meta: { success: { inPlace: true } },
    onSuccess: (_done, { toAgentId, toAgent }) => {
      refresh()
      toast.success(`${agentName} no longer hands work to ${toAgent}`, {
        id: `handoff-revoke-${agentId}-${toAgentId}`,
        action: {
          label: 'Undo',
          onClick: () =>
            void api
              .allowPair(agentId, toAgentId)
              .then(refresh, () => toast.error('Couldn’t put it back. Try again.')),
        },
      })
    },
    onError: failed,
  })
  const decide = useMutation({
    mutationFn: ({ handoffId, allow }: { handoffId: string; allow: boolean }) =>
      api.decide(handoffId, allow),
    meta: { success: { inPlace: true } },
    onSuccess: refresh,
    onError: failed,
  })
  const allow = async (candidate: HandoffCandidate) => {
    await api.allowPair(agentId, candidate.id)
    refresh()
  }
  const data = query.data
  const pairs = data?.data ?? []
  const waiting = data?.waiting ?? []
  const candidates = data?.candidates ?? []
  if (!manage && pairs.length === 0 && waiting.length === 0 && candidates.length === 0) return null
  const busy = revoke.isPending || decide.isPending
  return (
    <>
      <PanelCard
        card="handoffs"
        title="Hands off to"
        actions={
          candidates.length > 0 ? (
            <IconButton
              variant="invisible"
              size="icon-sm"
              label="Allow another agent"
              onClick={() => setPicking(true)}
            >
              <PlusIcon />
            </IconButton>
          ) : undefined
        }
      >
        {query.isError && !data ? (
          <CardFailed
            message="Who it hands work to could not be loaded."
            onRetry={() => void query.refetch()}
          />
        ) : query.isPending ? (
          <StateView state="loading" size="inline" message="Loading…" />
        ) : pairs.length === 0 && waiting.length === 0 ? (
          <StateView
            state="empty"
            size="inline"
            message="No agents yet. Add one with +, or allow one when this agent asks."
          />
        ) : (
          <div className="agent-panel-compact__handoffs">
            {waiting.map((request) => (
              <ListRow
                key={request.handoff_id}
                interactive={false}
                mark={<AgentAvatar seed={request.to_agent_id} size={24} state="attention" />}
                title={request.to_agent}
                sub={request.goal}
                clamp={2}
                note={[WAITING, ownerMeta(request.to_agent_owner)].filter(Boolean).join(' · ')}
                noteTone="warning"
                actionReveal="hover"
                action={
                  <span className="agent-panel-compact__row-actions">
                    <IconButton
                      variant="invisible"
                      size="icon-xs"
                      label={`Allow ${agentName} to hand off to ${request.to_agent}`}
                      disabled={busy}
                      onClick={() => decide.mutate({ handoffId: request.handoff_id, allow: true })}
                    >
                      <CheckIcon />
                    </IconButton>
                    <IconButton
                      variant="invisible"
                      size="icon-xs"
                      label={`Don’t allow ${agentName} to hand off to ${request.to_agent}`}
                      disabled={busy}
                      onClick={() => decide.mutate({ handoffId: request.handoff_id, allow: false })}
                    >
                      <XIcon />
                    </IconButton>
                  </span>
                }
              />
            ))}
            {pairs.map((pair) => (
              <ListRow
                key={pair.to_agent_id}
                href={agentHref(pair.to_agent_id)}
                mark={<AgentAvatar seed={pair.to_agent_id} size={24} />}
                title={pair.to_agent}
                sub={ownerLine(pair.to_agent_owner)}
                actionReveal="hover"
                action={
                  <IconButton
                    variant="danger"
                    size="icon-xs"
                    label={`Stop ${agentName} handing off to ${pair.to_agent}`}
                    disabled={busy}
                    onClick={() =>
                      revoke.mutate({ toAgentId: pair.to_agent_id, toAgent: pair.to_agent })
                    }
                  >
                    <XIcon />
                  </IconButton>
                }
              />
            ))}
            {error && <span role="status">{error}</span>}
          </div>
        )}
      </PanelCard>
      {picking && (
        <HandoffPickerDialog
          agentName={agentName}
          candidates={candidates}
          onPick={allow}
          onClose={() => setPicking(false)}
        />
      )}
    </>
  )
}

import { ButtonInline } from '@keboola/design'
import { PlusIcon, XIcon } from '@keboola/design/icons'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { IconButton, ListRow, StateView } from '../../patterns'
import { AgentAvatar } from '../../patterns/AgentAvatar'
import { shortDate } from '../../patterns/moment'
import { handoffKeys } from '../agent-handoffs/api'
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

const allowedOn = (at: string | null | undefined) =>
  at ? `Allowed ${shortDate(new Date(at))} by you` : 'Allowed by you'

const withOwner = (text: string, owner: string | null | undefined) => {
  const meta = ownerMeta(owner)
  return meta ? `${meta} · ${text}` : text
}

const ownedName = (name: string, owner: string | null | undefined) => {
  const meta = ownerMeta(owner)
  return meta ? `${name} (${meta})` : name
}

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
    mutationFn: (toAgentId: string) => api.revokePair(agentId, toAgentId),
    meta: { success: { inPlace: true } },
    onSuccess: refresh,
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
        ) : (
          <div className="tw:flex tw:flex-col">
            {waiting.map((request) => (
              <ListRow
                key={request.handoff_id}
                mark={<AgentAvatar seed={request.to_agent_id} size={24} state="attention" />}
                title={`Wants to hand off to ${ownedName(request.to_agent, request.to_agent_owner)}`}
                sub={request.goal}
                clamp={2}
                interactive={false}
                action={
                  <span className="agent-panel-compact__actions">
                    <ButtonInline
                      color="link"
                      disabled={busy}
                      onClick={() => decide.mutate({ handoffId: request.handoff_id, allow: true })}
                    >
                      Allow
                    </ButtonInline>
                    <ButtonInline
                      color="link"
                      disabled={busy}
                      onClick={() => decide.mutate({ handoffId: request.handoff_id, allow: false })}
                    >
                      Deny
                    </ButtonInline>
                  </span>
                }
              />
            ))}
            {pairs.length === 0 && waiting.length === 0 ? (
              <StateView
                state="empty"
                size="inline"
                message="No agents yet. Unattended runs ask before handing work on."
              />
            ) : (
              pairs.map((pair) => (
                <ListRow
                  key={pair.to_agent_id}
                  mark={<AgentAvatar seed={pair.to_agent_id} size={24} />}
                  title={pair.to_agent}
                  sub={withOwner(allowedOn(pair.allowed_at), pair.to_agent_owner)}
                  interactive={false}
                  action={
                    <IconButton
                      variant="invisible"
                      size="icon-xs"
                      label={`Stop ${agentName} handing off to ${pair.to_agent}`}
                      disabled={busy}
                      onClick={() => revoke.mutate(pair.to_agent_id)}
                    >
                      <XIcon />
                    </IconButton>
                  }
                />
              ))
            )}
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

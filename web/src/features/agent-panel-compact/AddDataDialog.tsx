import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { unwrap } from '../../api/errors'
import { humanError } from '../../api/errorMessages'
import { StateView } from '../../patterns'
import { toast } from '../../patterns/toast'
import { agentBuilderApi } from '../agent-settings/api'
import { KnowledgePicker } from '../agent-settings/IngredientPicker'
import { agentDetailKey, agentReachKey } from '../agents-list/agentQueries'
import type { CompactPanelApi } from './api'

const knowledgeOf = (row: unknown): string[] => {
  const value = row && typeof row === 'object' ? Reflect.get(row, 'knowledge') : undefined
  return Array.isArray(value) ? value.filter((v): v is string => typeof v === 'string') : []
}

export function AddDataDialog({
  api,
  agentId,
  onClose,
}: {
  api: CompactPanelApi
  agentId: string
  onClose: () => void
}) {
  const queryClient = useQueryClient()
  const context = useQuery({
    queryKey: ['agent-panel-knowledge-pool'],
    queryFn: () => agentBuilderApi(api.client).context(),
    retry: false,
  })
  const detail = useQuery({
    queryKey: agentDetailKey(agentId),
    queryFn: () =>
      unwrap(
        api.client.GET('/api/v1/agents/{agent_id}', { params: { path: { agent_id: agentId } } }),
      ),
    retry: false,
  })
  const [attached, setAttached] = useState<string[] | null>(null)
  const current = attached ?? knowledgeOf(detail.data)
  const save = useMutation({
    mutationFn: (knowledge: string[]) =>
      api.saveKnowledge(
        agentId,
        knowledge,
        new Set(
          (context.data?.knowledge ?? []).filter((s) => s.kind === 'memory').map((s) => s.id),
        ),
      ),
    meta: { success: { inPlace: true } },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: agentDetailKey(agentId) })
      void queryClient.invalidateQueries({ queryKey: agentReachKey(agentId) })
    },
    onError: (error) => {
      setAttached(null)
      toast(humanError(error), 'error')
    },
  })
  if (context.isError || detail.isError)
    return (
      <StateView
        state="failed"
        message="What this agent can use could not be loaded."
        action={
          <Button
            variant="secondary"
            onClick={() => {
              void context.refetch()
              void detail.refetch()
            }}
          >
            Try again
          </Button>
        }
      />
    )
  if (!context.data || !detail.data) return <StateView state="loading" message="Loading data…" />
  return (
    <KnowledgePicker
      pool={context.data.knowledge}
      attached={current}
      onChange={(knowledge) => {
        setAttached(knowledge)
        save.mutate(knowledge)
      }}
      onClose={onClose}
    />
  )
}

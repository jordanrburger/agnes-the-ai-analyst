import { Button } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo, useState } from 'react'
import { unwrap } from '../../api/errors'
import { humanError } from '../../api/errorMessages'
import { StateView } from '../../patterns'
import { toast } from '../../patterns/toast'
import { CapabilitiesPicker } from '../agent-settings/IngredientPicker'
import { ingredientsApi } from '../agent-settings/ingredientsApi'
import { agentDetailKey, agentReachKey } from '../agents-list/agentQueries'
import type { CompactPanelApi } from './api'

const pluginsOf = (row: unknown): string[] => {
  const value = row && typeof row === 'object' ? Reflect.get(row, 'plugins') : undefined
  return Array.isArray(value) ? value.filter((v): v is string => typeof v === 'string') : []
}

export function AddSkillDialog({
  api,
  agentId,
  onClose,
}: {
  api: CompactPanelApi
  agentId: string
  onClose: () => void
}) {
  const queryClient = useQueryClient()
  const ingredients = useMemo(() => ingredientsApi(api.client), [api.client])
  const marketplace = useQuery({
    queryKey: ['agent-builder', 'marketplace'],
    queryFn: ingredients.marketplace,
    retry: false,
    staleTime: Infinity,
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
  const current = attached ?? pluginsOf(detail.data)
  const save = useMutation({
    mutationFn: (plugins: string[]) => api.savePlugins(agentId, plugins),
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
  if (marketplace.isError || detail.isError)
    return (
      <StateView
        state="failed"
        message="The skills and plugins could not be loaded."
        action={
          <Button
            variant="secondary"
            onClick={() => {
              void marketplace.refetch()
              void detail.refetch()
            }}
          >
            Try again
          </Button>
        }
      />
    )
  if (!marketplace.data || !detail.data)
    return <StateView state="loading" message="Loading skills and plugins…" />
  return (
    <CapabilitiesPicker
      pluginsOnly
      plugins={marketplace.data.items}
      connections={[]}
      connectionsFailed={false}
      isAdmin={false}
      attachedPlugins={current}
      attachedConnections={[]}
      onPlugins={(plugins) => {
        setAttached(plugins)
        save.mutate(plugins)
      }}
      onConnections={() => undefined}
      onClose={onClose}
    />
  )
}

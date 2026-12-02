import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useMemo } from 'react'
import type { ApiClient } from '../../api/client'
import { ApiError } from '../../api/errors'
import { toast } from '../../patterns/toast'
import { credentialErrorText } from './ingredients'
import { ingredientsApi } from './ingredientsApi'

export interface IngredientsScope {
  agentId: string
  saved: boolean
  canHoldTokens: boolean
  hasConnections: boolean
}

export const toolsetKey = (agentId: string) => ['agent-builder', 'toolset', agentId]

const SAVE_FAILED = 'Could not save the token — try again.'

export function useIngredients(api: ApiClient, scope: IngredientsScope) {
  const client = useMemo(() => ingredientsApi(api), [api])
  const queryClient = useQueryClient()
  const credentialsKey = ['agent-builder', 'credentials', scope.agentId]

  const marketplace = useQuery({
    queryKey: ['agent-builder', 'marketplace'],
    queryFn: client.marketplace,
    retry: false,
    staleTime: Infinity,
  })
  const connections = useQuery({
    queryKey: ['agent-builder', 'connections'],
    queryFn: client.connections,
    retry: false,
    staleTime: Infinity,
  })
  const myConnections = useQuery({
    queryKey: ['agent-builder', 'my-connections'],
    queryFn: client.myConnections,
    enabled: scope.hasConnections,
    retry: false,
    staleTime: Infinity,
  })
  const credentials = useQuery({
    queryKey: credentialsKey,
    queryFn: () => client.credentials(scope.agentId),
    enabled: scope.saved && scope.canHoldTokens,
    retry: false,
  })
  const toolset = useQuery({
    queryKey: toolsetKey(scope.agentId),
    queryFn: () => client.toolset(scope.agentId),
    enabled: scope.saved,
    retry: false,
  })

  const refreshCredentials = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: credentialsKey }),
      queryClient.invalidateQueries({ queryKey: toolsetKey(scope.agentId) }),
    ])

  const saveCredential = useMutation({
    mutationFn: ({ sourceId, value }: { sourceId: string; value: string }) =>
      client.saveCredential(scope.agentId, sourceId, value),
    onSuccess: () => {
      toast.success('Token saved — the agent now signs in with its own token there.')
      void refreshCredentials()
    },
  })

  const deleteCredential = useMutation({
    mutationFn: (sourceId: string) => client.deleteCredential(scope.agentId, sourceId),
    onSuccess: () => {
      toast.success('Token removed.')
      void refreshCredentials()
    },
    onError: () => toast.error('Could not remove the token — try again.'),
  })

  return {
    plugins: marketplace.data?.items ?? null,
    pluginsPartial: marketplace.data?.complete === false,
    pluginsFailed: marketplace.isError,
    pluginsQuery: marketplace,
    connections: connections.data ?? null,
    connectionsFailed: connections.isError,
    myConnections: myConnections.data ?? null,
    myConnectionsFailed: myConnections.isError,
    credentials: {
      rows: credentials.data ?? null,
      unavailable: credentials.isError,
    },
    toolset: {
      body: toolset.data ?? null,
      failed: toolset.isError,
    },
    saveCredential: {
      run: saveCredential.mutateAsync,
      busy: saveCredential.isPending,
      error: saveCredential.error
        ? credentialErrorText(
            saveCredential.error instanceof ApiError ? saveCredential.error.detail : null,
            SAVE_FAILED,
          )
        : null,
      reset: saveCredential.reset,
    },
    deleteCredential: (sourceId: string) => deleteCredential.mutate(sourceId),
  }
}

export type Ingredients = ReturnType<typeof useIngredients>

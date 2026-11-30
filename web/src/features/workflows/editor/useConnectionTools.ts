import { useQueries } from '@tanstack/react-query'
import { useMemo } from 'react'
import { ApiError } from '../../../api/errors'
import { humanError } from '../../../api/errorMessages'
import type { WorkflowsApi } from '../api'
import { CONNECTION_TOOLS_KEY } from '../keys'
import type { Definition } from '../types'
import type { ProviderConnections, ProviderState } from './agentTools'
import {
  connectionBindings,
  type ConnectionToolChoice,
  type ConnectionToolChoices,
} from './connectionTools'

export function useConnectionTools(
  client: WorkflowsApi,
  definition: Definition | undefined,
  enabled: boolean,
): ConnectionToolChoices | undefined {
  const signature = JSON.stringify(enabled ? connectionBindings(definition) : [])
  const bindings = useMemo(
    () => JSON.parse(signature) as ReturnType<typeof connectionBindings>,
    [signature],
  )
  const answers = useQueries({
    queries: bindings.map(({ connection }) => ({
      queryKey: CONNECTION_TOOLS_KEY(connection),
      queryFn: () => client.connectionTools(connection),
      retry: false,
      staleTime: 60_000,
    })),
    combine: (results) =>
      results.map((result) => ({
        data: result.data?.source ? result.data : undefined,
        failed: result.isError,
        hidden:
          (result.data !== undefined && !result.data.source) ||
          (result.error instanceof ApiError && result.error.status === 404),
        error: result.isError ? humanError(result.error) : undefined,
        refetch: result.refetch,
      })),
  })
  return useMemo(() => {
    if (bindings.length === 0) return undefined
    return new Map<string, ConnectionToolChoice>(
      bindings.map(({ binding, connection }, index) => {
        const answer = answers[index]
        const data = answer?.data
        const choice: ConnectionToolChoice = {
          binding,
          connection,
          state: data ? 'ready' : answer?.hidden ? 'hidden' : answer?.failed ? 'failed' : 'loading',
          error: answer?.error,
          retry: answer ? () => void answer.refetch() : undefined,
          personalLogin: data?.source?.personal_login === true,
          tools: (data?.tools ?? []).map((tool) => ({
            name: tool.name,
            description: tool.description,
            schema: tool.input_schema,
            readOnly: tool.read_only,
            mayCall: tool.may_call,
          })),
        }
        return [binding, choice]
      }),
    )
  }, [bindings, answers])
}

export function useProviderConnections(
  client: WorkflowsApi,
  providers: readonly string[],
): ProviderConnections | undefined {
  const signature = JSON.stringify(providers)
  const names = useMemo(() => JSON.parse(signature) as string[], [signature])
  const answers = useQueries({
    queries: names.map((provider) => ({
      queryKey: CONNECTION_TOOLS_KEY(provider),
      queryFn: () => client.connectionTools(provider),
      retry: false,
      staleTime: 60_000,
    })),
    combine: (results) =>
      results.map((result) => ({
        ready: Boolean(result.data?.source),
        missing:
          (result.data !== undefined && !result.data.source) ||
          (result.error instanceof ApiError && result.error.status === 404),
        failed: result.isError,
      })),
  })
  return useMemo(() => {
    if (names.length === 0) return undefined
    return new Map<string, ProviderState>(
      names.map((provider, index) => {
        const answer = answers[index]
        const state: ProviderState = answer?.ready
          ? 'ready'
          : answer?.missing
            ? 'missing'
            : answer?.failed
              ? 'failed'
              : 'loading'
        return [provider, state]
      }),
    )
  }, [names, answers])
}

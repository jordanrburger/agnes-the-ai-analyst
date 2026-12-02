import { useMutation, useQueryClient } from '@tanstack/react-query'
import { ApiError } from '../../api/errors'
import { toast } from '../../patterns/toast'
import { call, PEOPLE_KEY } from '../people/api'
import { personName, type AgentResponsibility } from '../people/model'

export const responsibilitiesKey = (agentId: string) => ['agent-panel', 'place', agentId] as const

const agentPath = (agentId: string) => `/api/v1/agents/${encodeURIComponent(agentId)}`

export const responsibilitiesApi = {
  save: (agentId: string, responsibilities: string[]) =>
    call<{ responsibilities?: AgentResponsibility[]; responsibilities_change_id?: string }>(
      'PUT',
      agentPath(agentId),
      { responsibilities },
    ),
  undo: (changeId: string) =>
    call<unknown>('POST', `/api/v1/agent-settings-changes/${encodeURIComponent(changeId)}/undo`),
}

export function provenance(item: AgentResponsibility): string | undefined {
  if (!item.proposed_by_agent) return undefined
  return item.approved_by
    ? `Proposed by the agent, approved by ${personName(item.approved_by)}`
    : 'Proposed by the agent'
}

export function responsibilitiesRefusal(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.code === 'people_disabled')
      return 'The People section is switched off on this instance.'
    if (error.status === 403) return 'Only the agent’s owner can change what it answers for.'
    if (error.status === 404) return 'This agent no longer exists.'
  }
  return 'The change could not be saved. Try again.'
}

interface SaveInput {
  texts: string[]
  before: string[]
  said: string
  undo?: boolean
}

export function useResponsibilitiesSave(agentId: string) {
  const queryClient = useQueryClient()
  const save = useMutation({
    mutationFn: ({ texts }: SaveInput) => responsibilitiesApi.save(agentId, texts),
    meta: { errorShownInline: true },
    onSuccess: (saved, { before, said, undo }) => {
      void Promise.all([
        queryClient.invalidateQueries({ queryKey: responsibilitiesKey(agentId) }),
        queryClient.invalidateQueries({ queryKey: PEOPLE_KEY }),
      ])
      if (undo) {
        toast.success('Put back where it was.')
        return
      }
      toast.success(said, {
        action: {
          label: 'Undo',
          onClick: () => {
            const failed = (failure: unknown) => toast.error(responsibilitiesRefusal(failure))
            if (saved.responsibilities_change_id) {
              responsibilitiesApi
                .undo(saved.responsibilities_change_id)
                .then(() => {
                  void Promise.all([
                    queryClient.invalidateQueries({ queryKey: responsibilitiesKey(agentId) }),
                    queryClient.invalidateQueries({ queryKey: PEOPLE_KEY }),
                  ])
                  toast.success('Put back where it was.')
                })
                .catch(failed)
              return
            }
            save.mutate({ texts: before, before: [], said: '', undo: true }, { onError: failed })
          },
        },
      })
    },
  })
  return save
}

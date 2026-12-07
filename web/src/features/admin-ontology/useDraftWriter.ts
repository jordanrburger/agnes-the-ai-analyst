import { useQueryClient, type QueryKey } from '@tanstack/react-query'
import { useCallback, useRef } from 'react'
import { ApiError } from '../../api/errors'
import { humanError } from '../../api/errorMessages'
import { toast } from '../../patterns/toast'
import type { Draft, DraftUpdate, OntologyClient, OntologyData } from './api'

export type Write = (change: (draft: Draft) => DraftUpdate) => Promise<Draft>
export type Adopt = (draft: Draft) => Promise<void>
export type Serialize = <T>(task: () => Promise<T>) => Promise<T>

export function useDraftWriter(client: OntologyClient, queryKey: QueryKey) {
  const queryClient = useQueryClient()
  const queue = useRef<Promise<unknown>>(Promise.resolve())

  const adopt: Adopt = useCallback(
    async (draft) => {
      await queryClient.cancelQueries({ queryKey, exact: true })
      queryClient.setQueryData<OntologyData>(queryKey, (data) => data && { ...data, draft })
    },
    [queryClient, queryKey],
  )

  const serialize: Serialize = useCallback((task) => {
    const run = queue.current.then(task)
    queue.current = run.catch(() => undefined)
    return run
  }, [])

  const write: Write = useCallback(
    (change) =>
      serialize(async () => {
        const data = queryClient.getQueryData<OntologyData>(queryKey)
        if (!data) throw new Error('The draft is not loaded.')
        const update = change(data.draft)
        if ((update.node_types || update.edge_types) && data.draft.updated_at) {
          update.expected_updated_at = data.draft.updated_at
        }
        try {
          const draft = await client.update(data.draft.id, update)
          await adopt(draft)
          return draft
        } catch (error) {
          if (error instanceof ApiError && error.status === 409) {
            await adopt(await client.getDraft(data.draft.id))
          }
          throw error
        }
      }),
    [adopt, client, queryClient, queryKey, serialize],
  )

  return { write, adopt, serialize }
}

export async function reported(action: Promise<unknown>): Promise<boolean> {
  try {
    await action
    return true
  } catch (error) {
    toast(humanError(error), 'error')
    return false
  }
}

import { useQueryClient, type QueryKey } from '@tanstack/react-query'
import { useCallback, useRef } from 'react'
import { humanError } from '../../api/errorMessages'
import { toast } from '../../patterns/toast'
import type { Draft, DraftUpdate, OntologyClient, OntologyData } from './api'

export type Write = (change: (draft: Draft) => DraftUpdate) => Promise<Draft>
export type Adopt = (draft: Draft) => Promise<void>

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

  const write: Write = useCallback(
    (change) => {
      const run = queue.current.then(async () => {
        const data = queryClient.getQueryData<OntologyData>(queryKey)
        if (!data) throw new Error('The draft is not loaded.')
        const draft = await client.update(data.draft.id, change(data.draft))
        await adopt(draft)
        return draft
      })
      queue.current = run.catch(() => undefined)
      return run
    },
    [adopt, client, queryClient, queryKey],
  )

  return { write, adopt }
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

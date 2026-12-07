import { useQueryClient } from '@tanstack/react-query'
import type { ApiClient } from '../../api/client'
import { humanError } from '../../api/errorMessages'
import { toast } from '../../patterns/toast'
import { errorText } from '../artifact-viewer/settings/autosave'
import { brainMessage } from './types'

export function useRemoveFromBrain(api: ApiClient, id: string, canAdd = true): () => Promise<void> {
  const queryClient = useQueryClient()
  const refresh = () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: ['artifact-viewer', id] }),
      queryClient.invalidateQueries({ queryKey: ['artifacts-filters'] }),
    ])
  const setAdded = async (added: boolean) => {
    const { data, error, response } = await api.PUT('/api/artifacts/{artifact_id}/brain', {
      params: { path: { artifact_id: id } },
      body: { added },
    })
    if (error || !response.ok)
      throw new Error(
        errorText(
          error,
          added
            ? 'It couldn’t be sourced for the Brain.'
            : 'It couldn’t be removed from the Brain.',
        ),
      )
    return data
  }
  const undo = async () => {
    try {
      const data = await setAdded(true)
      toast.success(brainMessage(data?.message, 'Sourced for the Brain again.'))
      await refresh()
    } catch (e) {
      toast.error(humanError(e))
    }
  }
  return async () => {
    try {
      const data = await setAdded(false)
      toast.success(
        brainMessage(data?.message, 'Removed from the Brain.'),
        canAdd ? { action: { label: 'Undo', onClick: () => void undo() } } : undefined,
      )
      await refresh()
    } catch (e) {
      toast.error(humanError(e))
    }
  }
}

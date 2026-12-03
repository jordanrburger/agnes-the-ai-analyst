import { Badge, Button } from '@keboola/design'
import { useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { ApiClient } from '../../api/client'
import { humanError } from '../../api/errorMessages'
import { toast } from '../../patterns/toast'
import { errorText } from '../artifact-viewer/settings/autosave'

export function BrainArtifactBadge({
  api,
  id,
  domainLabel,
  canRemove,
}: {
  api: ApiClient
  id: string
  domainLabel?: string | null
  canRemove: boolean
}) {
  const queryClient = useQueryClient()
  const [busy, setBusy] = useState(false)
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
          added ? 'It couldn’t be added to the Brain.' : 'It couldn’t be removed from the Brain.',
        ),
      )
    return data
  }
  const undo = async () => {
    try {
      const data = await setAdded(true)
      toast.success(data?.message ?? 'Added back to the Brain.')
      await refresh()
    } catch (e) {
      toast.error(humanError(e))
    }
  }
  const remove = async () => {
    setBusy(true)
    try {
      const data = await setAdded(false)
      toast.success(data?.message ?? 'Removed from the Brain.', {
        action: { label: 'Undo', onClick: () => void undo() },
      })
      await refresh()
    } catch (e) {
      toast.error(humanError(e))
    } finally {
      setBusy(false)
    }
  }
  return (
    <>
      <Badge variant="pill" color="purple-inverse">
        {domainLabel ? `Brain Artifact · ${domainLabel}` : 'Brain Artifact'}
      </Badge>
      {canRemove && (
        <Button
          type="button"
          variant="invisible"
          size="small"
          disabled={busy}
          onClick={() => void remove()}
        >
          Remove from the Brain
        </Button>
      )}
    </>
  )
}

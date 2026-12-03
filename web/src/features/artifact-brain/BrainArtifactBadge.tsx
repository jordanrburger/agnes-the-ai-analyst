import { Badge, Button } from '@keboola/design'
import { useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { ApiClient } from '../../api/client'
import { humanError } from '../../api/errorMessages'
import { toast } from '../../patterns/toast'
import { errorText } from '../artifact-viewer/settings/autosave'
import type { BrainResult } from './types'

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
  const remove = async () => {
    setBusy(true)
    try {
      const { data, error, response } = await api.PUT(
        '/api/artifacts/{artifact_id}/brain' as never,
        {
          params: { path: { artifact_id: id } },
          body: { added: false },
        } as never,
      )
      if (error || !response.ok)
        throw new Error(errorText(error, 'It couldn’t be removed from the Brain.'))
      toast.success((data as BrainResult | undefined)?.message ?? 'Removed from the Brain.')
      await Promise.all([
        queryClient.invalidateQueries({ queryKey: ['artifact-viewer', id] }),
        queryClient.invalidateQueries({ queryKey: ['artifacts-filters'] }),
      ])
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
          Remove
        </Button>
      )}
    </>
  )
}

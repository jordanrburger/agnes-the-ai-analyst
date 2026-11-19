import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { ConfirmAction } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import { toast } from '../../patterns/toast'
import { PEOPLE_KEY } from '../people/api'
import { ADMIN_DIRECTORY_KEY, directoryFailure, removeSource } from './api'
import { removalOutcome } from './importSummary'

export interface RemoveSourceDialogProps {
  source: string
  people: number
  onClose: () => void
}

export function RemoveSourceDialog({ source, people, onClose }: RemoveSourceDialogProps) {
  const queryClient = useQueryClient()
  const [error, setError] = useState<string | undefined>()
  const remove = useMutation({
    mutationFn: () => removeSource(source),
    meta: { success: { inPlace: true }, errorShownInline: true },
    onSuccess: (result) => {
      toast.success(removalOutcome(result))
      void queryClient.invalidateQueries({ queryKey: ADMIN_DIRECTORY_KEY })
      void queryClient.invalidateQueries({ queryKey: PEOPLE_KEY })
      onClose()
    },
    onError: (failure) => setError(directoryFailure(failure)),
  })
  return (
    <ConfirmAction
      open
      title={`Remove ${source}?`}
      body={
        people > 0
          ? `${pluralize(people, 'person', 'people')} leave the directory, unless directory sync still reports them, and the fields an admin corrected for them go too. This cannot be undone; import the file again to bring them back.`
          : `${source} holds nobody, so nobody leaves. The source is removed from the list.`
      }
      confirmLabel={`Remove ${source}`}
      busyLabel="Removing…"
      busy={remove.isPending}
      error={error}
      onCancel={onClose}
      onConfirm={() => {
        setError(undefined)
        remove.mutate()
      }}
    />
  )
}

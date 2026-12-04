import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { ConfirmAction } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import { toast } from '../../patterns/toast'
import { PEOPLE_KEY } from '../people/api'
import { ADMIN_DIRECTORY_KEY, directoryFailure, removeSource } from './api'
import { removalOutcome } from './importSummary'
import { currentBrand } from '../../brand'

export interface RemoveSourceDialogProps {
  source: string
  people: number
  scim?: boolean
  main?: boolean
  onClose: () => void
}

export function scimRemovalBody(source: string, people: number): string {
  const who =
    people > 0
      ? `${pluralize(people, 'person', 'people')} depart with the grace period, unless another source or sync still reports them`
      : `${source} holds nobody, so nobody leaves`
  return `${who}. ${currentBrand().full} also drops the SCIM source’s settings and its token, so your identity provider is refused until you issue another one. Admin edits stay. This cannot be reverted from History, because the SCIM source was pushed, not imported from a file. To bring it back, add ${source} again and let your identity provider push everyone.`
}

function removalBody(source: string, people: number, scim?: boolean): string {
  if (scim) return scimRemovalBody(source, people)
  if (people > 0)
    return `${pluralize(people, 'person', 'people')} depart with the grace period and show in the Departed list, unless another source or directory sync still holds them. Admin edits stay. The removal is kept in the source’s history; find it under Removed sources to revert it.`
  return `${source} holds nobody, so nobody leaves. The source is removed from the list.`
}

export function RemoveSourceDialog({
  source,
  people,
  scim,
  main,
  onClose,
}: RemoveSourceDialogProps) {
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
      body={`${main ? `${source} is the main source. Removing it means there is no main source: Okta, Google and Microsoft add people again. ` : ''}${removalBody(source, people, scim)}`}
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

import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { ConfirmAction } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import { toast } from '../../patterns/toast'
import { PEOPLE_KEY } from '../people/api'
import { ADMIN_DIRECTORY_KEY, directoryFailure, removeSource } from './api'
import { PERSONIO, SCIM, WORKDAY, type HrKind } from './hrSources'
import { removalOutcome } from './importSummary'

export interface RemoveSourceDialogProps {
  source: string
  people: number
  kind?: HrKind
  onClose: () => void
}

const DROPPED: Record<HrKind, string> = {
  [WORKDAY]: 'its settings and the password in the secret vault',
  [PERSONIO]:
    'its settings, the client secret and the signing secret in the secret vault, and the webhook at Personio (if Personio cannot be reached, delete the webhook there yourself)',
  [SCIM]:
    'its settings and its token, so your identity provider is refused until you issue another one',
}

export function hrRemovalBody(source: string, people: number, kind: HrKind): string {
  const who =
    people > 0
      ? `${pluralize(people, 'person', 'people')} leave the directory, unless another source or sync still reports them`
      : `${source} holds nobody, so nobody leaves`
  return `${who}. Agnes also drops ${DROPPED[kind]}. Admin edits stay. This cannot be reverted from History, because the source was read, not imported from a file. To bring it back, add ${source} again and let it read everyone.`
}

export function RemoveSourceDialog({ source, people, kind, onClose }: RemoveSourceDialogProps) {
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
        kind
          ? hrRemovalBody(source, people, kind)
          : people > 0
            ? `${pluralize(people, 'person', 'people')} leave the directory, unless directory sync still reports them. Admin edits stay. The removal is kept in the source’s history; find it under Removed sources to revert it.`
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

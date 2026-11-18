import { Button, FormGroup, Label } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useId, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { apiErrorCode, humanError } from '../../api/errorMessages'
import { rawDetail } from '../../api/errors'
import { DialogShell } from '../../patterns'
import { personLabel, type PersonOption } from '../../patterns/PersonPicker'
import { pluralize } from '../../patterns/pluralize'
import { toast } from '../../patterns/toast'
import { AdminPersonPicker } from '../artifact-handover/AdminPersonPicker'
import { telemetryHealthApi, type SuggestedAccount, type UnassignedIdentity } from './api'

export const SUGGESTION_REASON: Record<
  SuggestedAccount['reason'],
  { short: string; long: string }
> = {
  email: { short: 'Same email', long: 'Same email as the identity hint.' },
  contractor: {
    short: 'Contractor address',
    long: 'The identity hint is this email with the contractor prefix c_.',
  },
  name: {
    short: 'Name match, check first',
    long: 'The name in the identity hint matches this person’s name. Check it is them.',
  },
}

const ERRORS: Record<string, string> = {
  user_not_found: 'Nobody has that account here. Pick someone else.',
  user_not_assignable:
    'That account is deactivated or a service account. Pick a person with an active account.',
  identity_not_found: 'This identity is no longer on record. Reload the page.',
  transcript_access_required: 'Assigning an identity needs transcript access. Ask a super admin.',
}

function assignError(error: unknown): string {
  const detail = rawDetail(error)
  const code =
    (detail && typeof detail === 'object' && 'code' in detail ? String(detail.code) : undefined) ??
    apiErrorCode(error)
  return (code && ERRORS[code]) || humanError(error)
}

export function AssignIdentityDialog({
  api,
  identity,
  onClose,
}: {
  api: ApiClient
  identity: UnassignedIdentity
  onClose: () => void
}) {
  const personId = useId()
  const queryClient = useQueryClient()
  const suggestion = identity.suggestion
  const [person, setPerson] = useState<PersonOption | null>(
    suggestion ? { id: suggestion.user_id, email: suggestion.email, name: suggestion.name } : null,
  )
  const assign = useMutation({
    mutationFn: (chosen: PersonOption) => telemetryHealthApi(api).assign(identity.id, chosen.id),
    meta: { errorShownInline: true },
    onSuccess: (assigned, chosen) => {
      toast.success(
        `Assigned ${identity.value} to ${personLabel(chosen)}. ${pluralize(assigned.reowned_sessions, 'session')} moved.`,
      )
      void queryClient.invalidateQueries({ queryKey: ['admin-telemetry-health'] })
      onClose()
    },
  })
  const showReason = suggestion && person?.id === suggestion.user_id
  return (
    <DialogShell
      open
      title="Assign identity"
      body={`Sessions from ${identity.value} will count toward the person you pick, including the ones already received.`}
      initialFocusId={personId}
      onDismiss={onClose}
      error={assign.error ? assignError(assign.error) : undefined}
      actions={
        <>
          <Button variant="invisible" onClick={onClose} disabled={assign.isPending}>
            Cancel
          </Button>
          <Button
            variant="primary"
            disabled={person === null || assign.isPending}
            disabledReason={person === null ? 'Pick a person first' : undefined}
            onClick={() => person && assign.mutate(person)}
          >
            {assign.isPending ? 'Assigning…' : 'Assign'}
          </Button>
        </>
      }
    >
      <FormGroup>
        <Label htmlFor={personId}>Person</Label>
        <AdminPersonPicker
          api={api}
          id={personId}
          label="Person"
          value={person}
          onChange={setPerson}
          disabled={assign.isPending}
          blockInactive
        />
        {showReason && (
          <FormGroup.Help>Suggested. {SUGGESTION_REASON[suggestion.reason].long}</FormGroup.Help>
        )}
      </FormGroup>
    </DialogShell>
  )
}

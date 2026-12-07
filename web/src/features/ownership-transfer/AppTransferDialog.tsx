import { Checkbox, FormGroup, Label, Textarea } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useCallback, useId, useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { ConfirmAction } from '../../patterns'
import { PersonPicker, type PersonOption } from '../../patterns/PersonPicker'
import { toast } from '../../patterns/toast'
import { artifactDetailApi } from '../artifact-detail/api'
import { appTransferApi, invalidateAppTransfer } from './appApi'
import { personName } from './api'
import { transferError } from './errors'

export const APP_MESSAGE_MAX = 1000

export interface AppTransferDialogProps {
  api: ApiClient
  slug: string
  ownerId: string | null | undefined
  ownerIdentity: boolean
  open: boolean
  onClose: () => void
}

const BODY =
  'Nothing changes until the person you pick accepts. When they do, the app’s old credentials stop working and the app is redeployed for them if they may deploy apps.'

export function AppTransferDialog({
  api,
  slug,
  ownerId,
  ownerIdentity,
  open,
  onClose,
}: AppTransferDialogProps) {
  const personId = useId()
  const messageId = useId()
  const keepId = useId()
  const confirmId = useId()
  const queryClient = useQueryClient()
  const client = useMemo(() => appTransferApi(api), [api])
  const people = useMemo(() => artifactDetailApi(api), [api])
  const [person, setPerson] = useState<PersonOption | null>(null)
  const [message, setMessage] = useState('')
  const [keep, setKeep] = useState(true)
  const [confirmed, setConfirmed] = useState(false)
  const search = useCallback(
    async (term: string): Promise<PersonOption[]> =>
      (await people.searchPeople(term)).map((match) => ({
        id: match.user_id,
        email: match.email,
        name: match.name,
      })),
    [people],
  )
  const send = useMutation({
    mutationFn: (draft: { toUserId: string; message: string }) =>
      client.offer(slug, {
        to_user_id: draft.toUserId,
        message: draft.message,
        keep_as_collaborator: keep,
        confirm_owner_data_access: ownerIdentity && confirmed,
      }),
    onSuccess: (offer) => {
      toast.success(`Offer sent to ${personName(offer.to_user)}`)
      invalidateAppTransfer(queryClient, slug)
      close()
    },
  })
  const close = () => {
    setPerson(null)
    setMessage('')
    setKeep(true)
    setConfirmed(false)
    send.reset()
    onClose()
  }
  return (
    <ConfirmAction
      open={open}
      title="Hand over this app"
      body={BODY}
      confirmLabel="Send offer"
      busyLabel="Sending…"
      tone="primary"
      busy={send.isPending}
      confirmDisabled={person === null || (ownerIdentity && !confirmed)}
      error={send.error ? transferError(send.error) : undefined}
      initialFocusId={personId}
      onCancel={close}
      onConfirm={() => {
        if (person) send.mutate({ toUserId: person.id, message: message.trim() })
      }}
    >
      <FormGroup>
        <Label htmlFor={personId}>New owner</Label>
        <PersonPicker
          id={personId}
          aria-label="New owner"
          source="app-transfer-people"
          search={search}
          value={person}
          onChange={setPerson}
          disabled={send.isPending}
          taken={(candidate) => (candidate.id === ownerId ? 'You' : null)}
        />
      </FormGroup>
      <FormGroup>
        <Label htmlFor={messageId}>Message (optional)</Label>
        <Textarea
          id={messageId}
          disabled={send.isPending}
          value={message}
          maxLength={APP_MESSAGE_MAX}
          minRows={3}
          onValueChange={setMessage}
        />
      </FormGroup>
      <div className="tw:flex tw:items-center tw:gap-2">
        <Checkbox
          id={keepId}
          checked={keep}
          disabled={send.isPending}
          onCheckedChange={(checked) => setKeep(checked === true)}
        />
        <Label htmlFor={keepId}>Stay on as a collaborator</Label>
      </div>
      {ownerIdentity && (
        <div className="tw:flex tw:items-start tw:gap-2">
          <Checkbox
            id={confirmId}
            checked={confirmed}
            disabled={send.isPending}
            onCheckedChange={(checked) => setConfirmed(checked === true)}
          />
          <Label htmlFor={confirmId}>
            This app reads data with its owner’s access. After the hand-over it reads what the new
            owner can reach, and everyone who opens it sees that.
          </Label>
        </div>
      )}
    </ConfirmAction>
  )
}

import { FormGroup, Label, Textarea } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useCallback, useId, useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { ConfirmAction } from '../../patterns'
import { PersonPicker, type PersonOption } from '../../patterns/PersonPicker'
import { toast } from '../../patterns/toast'
import { artifactDetailApi } from '../artifact-detail/api'
import { invalidateTransfer, ownershipTransferApi, personName } from './api'
import { transferError } from './errors'

export const MESSAGE_MAX = 1000

export interface TransferDialogProps {
  api: ApiClient
  artifactId: string
  ownerId: string | null | undefined
  open: boolean
  onClose: () => void
}

export function TransferDialog({ api, artifactId, ownerId, open, onClose }: TransferDialogProps) {
  const personId = useId()
  const messageId = useId()
  const queryClient = useQueryClient()
  const client = useMemo(() => ownershipTransferApi(api), [api])
  const people = useMemo(() => artifactDetailApi(api), [api])
  const [person, setPerson] = useState<PersonOption | null>(null)
  const [message, setMessage] = useState('')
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
      client.offer(artifactId, { to_user_id: draft.toUserId, message: draft.message }),
    onSuccess: (offer) => {
      toast.success(`Offer sent to ${personName(offer.to_user)}`)
      invalidateTransfer(queryClient, artifactId)
      close()
    },
  })
  const close = () => {
    setPerson(null)
    setMessage('')
    send.reset()
    onClose()
  }
  return (
    <ConfirmAction
      open={open}
      title="Offer ownership"
      body="Nothing changes until the person you pick accepts. You stay on as an Editor. They take the artifact as it is when they accept. The artifact’s title and your message are sent to them by email and chat."
      confirmLabel="Send offer"
      busyLabel="Sending…"
      tone="primary"
      busy={send.isPending}
      confirmDisabled={person === null}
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
          source="artifact-people"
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
          maxLength={MESSAGE_MAX}
          minRows={3}
          onValueChange={setMessage}
        />
      </FormGroup>
    </ConfirmAction>
  )
}

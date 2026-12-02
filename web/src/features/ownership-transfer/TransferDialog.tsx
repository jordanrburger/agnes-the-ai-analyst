import { FormGroup, Label, Textarea } from '@keboola/design'
import { Check } from '@keboola/design/icons'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useCallback, useId, useMemo, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { ConfirmAction } from '../../patterns'
import { PersonPicker, type PersonOption } from '../../patterns/PersonPicker'
import { toast } from '../../patterns/toast'
import { artifactDetailApi } from '../artifact-detail/api'
import { firstName, invalidateTransfer, ownershipTransferApi, personName } from './api'
import { transferError } from './errors'

export const MESSAGE_MAX = 1000

export interface TransferDialogProps {
  api: ApiClient
  artifactId: string
  ownerId: string | null | undefined
  open: boolean
  onClose: () => void
  facts?: { brand: string }
  initialPerson?: PersonOption | null
}

const BODY =
  'Nothing changes until the person you pick accepts. You stay on as an Editor. They take the artifact as it is when they accept. The artifact’s title and your message are sent to them by email and chat.'

export function offerFacts(person: PersonOption | null, brand: string): string[] {
  const who = person ? firstName(person) : 'the new owner'
  const Who = person ? who : 'The new owner'
  return [
    `Nothing changes until ${who} accepts.`,
    'You stay as an Editor.',
    `${Who} takes it as it is when they accept, with its sharing and live data.`,
    `${Who} gets the title and your message by email and in ${brand}.`,
  ]
}

export function TransferDialog({
  api,
  artifactId,
  ownerId,
  open,
  onClose,
  facts,
  initialPerson = null,
}: TransferDialogProps) {
  const personId = useId()
  const messageId = useId()
  const queryClient = useQueryClient()
  const client = useMemo(() => ownershipTransferApi(api), [api])
  const people = useMemo(() => artifactDetailApi(api), [api])
  const [person, setPerson] = useState<PersonOption | null>(initialPerson)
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
      body={facts ? undefined : BODY}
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
      {facts && (
        <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-1.5 tw:p-0">
          {offerFacts(person, facts.brand).map((fact) => (
            <li key={fact} className="tw:flex tw:items-start tw:gap-2 tw:text-sm">
              <Check
                aria-hidden
                size={14}
                className="tw:mt-0.5 tw:shrink-0 tw:text-muted-foreground"
              />
              {fact}
            </li>
          ))}
        </ul>
      )}
    </ConfirmAction>
  )
}

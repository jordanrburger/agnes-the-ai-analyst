import { Button, Label, Textarea } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import type { ApiClient } from '../../../api/client'
import type { PersonOption } from '../../../patterns/PersonPicker'
import { DialogShell, StateView } from '../../../patterns'
import { toast } from '../../../patterns/toast'
import {
  EMPTY_SCOPE,
  collabKeys,
  type CollabClient,
  type GuardRails,
  type HarnessScope,
} from './collabApi'
import { collabErrorText } from './collabCopy'
import { InviteesField } from './InviteesField'
import { GuardRailsField, ScopePicker } from './LendFields'

const GuardRailsForm = ({
  client,
  sessionId,
  current,
  onDone,
}: {
  client: CollabClient
  sessionId: string
  current: GuardRails
  onDone: () => void
}) => {
  const queryClient = useQueryClient()
  const [markdown, setMarkdown] = useState(current.markdown)
  const [scope, setScope] = useState<HarnessScope>(current.scope ?? EMPTY_SCOPE)
  const save = useMutation({
    mutationFn: () => client.saveGuardRails(sessionId, markdown, scope),
    meta: { errorShownInline: true },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: collabKeys.session(sessionId) })
      void queryClient.invalidateQueries({ queryKey: collabKeys.guardRails(sessionId) })
      toast.success('Saved. It applies from the next use of what you lend.')
      onDone()
    },
  })
  return (
    <DialogShell
      open
      title="What you lend and your guard rails"
      size="large"
      onDismiss={onDone}
      error={save.error ? collabErrorText(save.error, 'Saving failed. Try again.') : undefined}
      actions={
        <>
          <Button variant="invisible" onClick={onDone}>
            Cancel
          </Button>
          <Button
            disabled={save.isPending}
            disabledReason={markdown.trim() ? undefined : 'Write your guard rails first.'}
            onClick={() => save.mutate()}
          >
            {save.isPending ? 'Saving…' : 'Save'}
          </Button>
        </>
      }
    >
      <div className="tw:flex tw:flex-col tw:gap-4">
        <ScopePicker client={client} scope={scope} disabled={save.isPending} onChange={setScope} />
        <GuardRailsField
          id="collab-rails-edit"
          value={markdown}
          disabled={save.isPending}
          onChange={setMarkdown}
        />
      </div>
    </DialogShell>
  )
}

export const GuardRailsDialog = ({
  client,
  sessionId,
  onDone,
}: {
  client: CollabClient
  sessionId: string
  onDone: () => void
}) => {
  const current = useQuery({
    queryKey: collabKeys.guardRails(sessionId),
    queryFn: () => client.guardRails(sessionId),
    retry: false,
    meta: { errorShownInline: true },
  })
  if (current.data) {
    return (
      <GuardRailsForm
        client={client}
        sessionId={sessionId}
        current={current.data}
        onDone={onDone}
      />
    )
  }
  return (
    <DialogShell
      open
      title="What you lend and your guard rails"
      onDismiss={onDone}
      actions={
        <Button variant="invisible" onClick={onDone}>
          Close
        </Button>
      }
    >
      {current.isError ? (
        <StateView
          state="failed"
          message={collabErrorText(current.error, 'Your guard rails could not be loaded.')}
          action={
            <Button variant="secondary" onClick={() => void current.refetch()}>
              Try again
            </Button>
          }
        />
      ) : (
        <StateView state="loading" message="Loading your guard rails" />
      )}
    </DialogShell>
  )
}

export const InviteDialog = ({
  api,
  client,
  sessionId,
  onDone,
}: {
  api: ApiClient
  client: CollabClient
  sessionId: string
  onDone: () => void
}) => {
  const queryClient = useQueryClient()
  const [people, setPeople] = useState<PersonOption[]>([])
  const [message, setMessage] = useState('')
  const invitees = people.map((person) => person.email)
  const invite = useMutation({
    mutationFn: () => client.invite(sessionId, invitees, message),
    meta: { errorShownInline: true },
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: collabKeys.session(sessionId) })
      toast.success(
        invitees.length === 1 ? 'Invitation sent.' : `${invitees.length} invitations sent.`,
      )
      onDone()
    },
  })
  return (
    <DialogShell
      open
      title="Invite people"
      onDismiss={onDone}
      initialFocusId="collab-invite-people"
      error={
        invite.error ? collabErrorText(invite.error, 'Inviting failed. Try again.') : undefined
      }
      actions={
        <>
          <Button variant="invisible" onClick={onDone}>
            Cancel
          </Button>
          <Button
            disabled={invite.isPending}
            disabledReason={
              invitees.length === 0 ? 'Add at least one person to invite.' : undefined
            }
            onClick={() => invite.mutate()}
          >
            {invite.isPending ? 'Sending…' : 'Send invitations'}
          </Button>
        </>
      }
    >
      <div className="tw:flex tw:flex-col tw:gap-3">
        <InviteesField
          api={api}
          id="collab-invite-people"
          people={people}
          busy={invite.isPending}
          onChange={setPeople}
        />
        <div className="tw:flex tw:flex-col tw:gap-1">
          <Label htmlFor="collab-invite-message">What you ask of them (optional)</Label>
          <Textarea
            id="collab-invite-message"
            maxLength={2000}
            value={message}
            onValueChange={setMessage}
            disabled={invite.isPending}
          />
        </div>
      </div>
    </DialogShell>
  )
}

import { Button, FormGroup, Label, Textarea, TextInput } from '@keboola/design'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useNavigate } from '@tanstack/react-router'
import { useEffect, useMemo, useState, type ReactNode } from 'react'
import type { ApiClient } from '../../../api/client'
import { placeErrors } from '../../../api/errorMessages'
import {
  DialogShell,
  GroupHeading,
  ListRow,
  StateView,
  type OverflowMenuItem,
} from '../../../patterns'
import {
  EMPTY_SCOPE,
  collabApi,
  collabKeys,
  useCollaborativeSessionsOn,
  sessionHref,
  type CollabClient,
  type HarnessScope,
} from './collabApi'
import { CONSENT_LABEL, collabErrorText } from './collabCopy'
import {
  PROMOTE_FIELDS,
  PROMOTE_FIELD_IDS,
  promoteFieldText,
  type PromoteField,
} from './promoteErrors'
import type { PersonOption } from '../../../patterns/PersonPicker'
import { InviteesField } from './InviteesField'
import { ConsentTick, GuardRailsField, ScopePicker } from './LendFields'

const PromoteDialog = ({
  api,
  client,
  chatId,
  title: initialTitle,
  onDone,
}: {
  api: ApiClient
  client: CollabClient
  chatId: string
  title: string
  onDone: () => void
}) => {
  const navigate = useNavigate()
  const queryClient = useQueryClient()
  const [title, setTitle] = useState(initialTitle)
  const [goal, setGoal] = useState('')
  const [people, setPeople] = useState<PersonOption[]>([])
  const [message, setMessage] = useState('')
  const list = useQuery({ queryKey: collabKeys.list, queryFn: () => client.list() })
  const [editedRails, setRails] = useState<string | null>(null)
  const rails = editedRails ?? list.data?.my_sharing_rules ?? ''
  const [scope, setScope] = useState<HarnessScope>(EMPTY_SCOPE)
  const [consent, setConsent] = useState(false)
  const promote = useMutation({
    mutationFn: () =>
      client.promote({
        conversationId: chatId,
        title,
        goal,
        invitees: people.map((person) => person.email),
        message,
        guardRails: rails,
        scope,
      }),
    meta: { errorShownInline: true, success: { inPlace: true } },
    onSuccess: (created) => {
      void queryClient.invalidateQueries({ queryKey: collabKeys.list })
      onDone()
      void navigate({
        to: '/chat',
        search: {
          channel: created.id,
          ...(created.my_member_session_thread_id
            ? { channel_thread: created.my_member_session_thread_id }
            : {}),
        },
      })
    },
  })
  const busy = promote.isPending
  const server = placeErrors(promote.error, PROMOTE_FIELDS)
  const placed = {
    at: (field: PromoteField) => promoteFieldText(promote.error, server, field),
    rest: server.rest,
  }
  const firstInError = PROMOTE_FIELD_IDS.find(({ field }) => placed.at(field))?.id
  useEffect(() => {
    if (firstInError) document.getElementById(firstInError)?.scrollIntoView?.({ block: 'center' })
  }, [promote.error, firstInError])
  return (
    <DialogShell
      open
      title="Make this chat collaborative"
      size="large"
      onDismiss={onDone}
      initialFocusId="collab-promote-title"
      error={placed.rest ? collabErrorText(promote.error, placed.rest) : undefined}
      actions={
        <>
          <Button variant="invisible" onClick={onDone}>
            Cancel
          </Button>
          <Button
            disabled={busy}
            disabledReason={
              !title.trim()
                ? 'Give the session a title.'
                : !rails.trim()
                  ? 'Write your guard rails first.'
                  : !consent
                    ? 'Tick the consent first.'
                    : undefined
            }
            onClick={() => promote.mutate()}
          >
            {busy ? 'Starting…' : 'Start the session'}
          </Button>
        </>
      }
    >
      <div className="tw:flex tw:flex-col tw:gap-4">
        <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
          The chat stays as it is. Its messages start the session's main session, and everyone you
          invite who accepts lends what they pick under their own guard rails.
        </p>
        <FormGroup state={placed.at('title') ? 'error' : 'default'}>
          <Label htmlFor="collab-promote-title">Title</Label>
          <TextInput
            id="collab-promote-title"
            value={title}
            onValueChange={setTitle}
            disabled={busy}
          />
          {placed.at('title') && (
            <FormGroup.Error role="alert">{placed.at('title')}</FormGroup.Error>
          )}
        </FormGroup>
        <FormGroup state={placed.at('goal') ? 'error' : 'default'}>
          <Label htmlFor="collab-promote-goal">What the session is for (optional)</Label>
          <TextInput
            id="collab-promote-goal"
            value={goal}
            onValueChange={setGoal}
            disabled={busy}
          />
          {placed.at('goal') && <FormGroup.Error role="alert">{placed.at('goal')}</FormGroup.Error>}
        </FormGroup>
        <InviteesField
          api={api}
          id="collab-promote-people"
          people={people}
          busy={busy}
          error={placed.at('invitees')}
          onChange={setPeople}
        />
        <FormGroup state={placed.at('message') ? 'error' : 'default'}>
          <Label htmlFor="collab-promote-message">What you ask of them (optional)</Label>
          <Textarea
            id="collab-promote-message"
            maxLength={2000}
            value={message}
            onValueChange={setMessage}
            disabled={busy}
          />
          {placed.at('message') && (
            <FormGroup.Error role="alert">{placed.at('message')}</FormGroup.Error>
          )}
        </FormGroup>
        <ScopePicker client={client} scope={scope} disabled={busy} onChange={setScope} />
        <GuardRailsField
          id="collab-promote-rails"
          value={rails}
          disabled={busy}
          error={placed.at('guard_rails')}
          onChange={setRails}
        />
        <ConsentTick checked={consent} disabled={busy} onChange={setConsent} text={CONSENT_LABEL} />
      </div>
    </DialogShell>
  )
}

const SessionsDialog = ({ client, onDone }: { client: CollabClient; onDone: () => void }) => {
  const list = useQuery({
    queryKey: collabKeys.list,
    queryFn: client.list,
    retry: false,
    meta: { errorShownInline: true },
  })
  const body = () => {
    if (list.isPending) return <StateView state="loading" message="Loading your sessions" />
    if (list.isError) {
      return (
        <StateView
          state="failed"
          message={collabErrorText(list.error, 'Your sessions could not be loaded.')}
          action={
            <Button variant="secondary" onClick={() => void list.refetch()}>
              Try again
            </Button>
          }
        />
      )
    }
    const { sessions, invitations } = list.data
    if (sessions.length === 0 && invitations.length === 0) {
      return (
        <StateView
          state="empty"
          message="You are in no Collaborative Session yet. Open a chat and choose Make collaborative in its menu."
        />
      )
    }
    return (
      <div className="tw:flex tw:flex-col tw:gap-2">
        {invitations.length > 0 && (
          <>
            <GroupHeading label="Invitations waiting for you" count={invitations.length} />
            <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-1 tw:p-0">
              {invitations.map((invitation) => (
                <li key={invitation.id}>
                  <ListRow
                    href={sessionHref(invitation.session_id)}
                    title={invitation.title}
                    sub={`${invitation.invited_by?.name || 'Someone'} invited you`}
                    strong
                    onClick={onDone}
                  />
                </li>
              ))}
            </ul>
          </>
        )}
        {sessions.length > 0 && (
          <>
            <GroupHeading label="Your sessions" count={sessions.length} />
            <ul className="tw:m-0 tw:flex tw:list-none tw:flex-col tw:gap-1 tw:p-0">
              {sessions.map((session) => (
                <li key={session.id}>
                  <ListRow
                    href={sessionHref(session.id, session.my_member_session_thread_id)}
                    title={session.title}
                    sub={`${session.member_count} people${session.archived ? ', archived' : ''}`}
                    muted={session.archived}
                    aria-label={`${session.title}${session.unread > 0 ? ', unread messages' : ''}`}
                    trailing={
                      session.unread > 0 ? (
                        <span
                          data-unread-dot
                          aria-hidden
                          className="tw:inline-block tw:size-2 tw:rounded-full tw:bg-primary"
                        />
                      ) : undefined
                    }
                    onClick={onDone}
                  />
                </li>
              ))}
            </ul>
          </>
        )}
      </div>
    )
  }
  return (
    <DialogShell
      open
      title="Collaborative Sessions"
      onDismiss={onDone}
      actions={
        <Button variant="invisible" onClick={onDone}>
          Close
        </Button>
      }
    >
      {body()}
    </DialogShell>
  )
}

export const useCollabMenu = ({
  api,
  chatId,
  title,
}: {
  api: ApiClient
  chatId: string | null
  title: string
}): { items: OverflowMenuItem[]; dialogs: ReactNode } => {
  const client = useMemo(() => collabApi(api), [api])
  const [open, setOpen] = useState<'promote' | 'list' | null>(null)
  const enabled = useCollaborativeSessionsOn()
  const available = useQuery({
    queryKey: collabKeys.list,
    queryFn: client.list,
    enabled,
    retry: false,
    meta: { errorShownInline: true },
  })
  if (!available.isSuccess) return { items: [], dialogs: null }
  const items: OverflowMenuItem[] = [
    ...(chatId ? [{ label: 'Make collaborative', onSelect: () => setOpen('promote') }] : []),
    { label: 'Collaborative Sessions', onSelect: () => setOpen('list') },
  ]
  const dialogs =
    open === 'promote' && chatId ? (
      <PromoteDialog
        api={api}
        client={client}
        chatId={chatId}
        title={title}
        onDone={() => setOpen(null)}
      />
    ) : open === 'list' ? (
      <SessionsDialog client={client} onDone={() => setOpen(null)} />
    ) : null
  return { items, dialogs }
}

import { Button, FormGroup, Label, TextInput } from '@keboola/design'
import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useRouter } from '@tanstack/react-router'
import { useEffect, useId, useState } from 'react'
import type { ApiClient } from '../../api/client'
import { humanError, isForbiddenError, placeErrors } from '../../api/errorMessages'
import { unwrap } from '../../api/errors'
import { ConfirmAction } from '../../patterns/ConfirmAction'
import { DialogShell } from '../../patterns/DialogShell'
import { Note } from '../../patterns/Note'
import { PersonPicker, personLabel, type PersonOption } from '../../patterns/PersonPicker'
import { brainScoreKeys, peopleQuery, SETS_PREFIX, type SetDetail, type SetPersona } from './api'
import { personaName, useRefreshSet } from './setView'

type SetRecord = SetDetail['set']

export function NewSetDialog({
  api,
  open,
  onClose,
}: {
  api: ApiClient
  open: boolean
  onClose: () => void
}) {
  const router = useRouter()
  const queryClient = useQueryClient()
  const nameId = useId()
  const [title, setTitle] = useState('')
  useEffect(() => {
    if (open) setTitle('')
  }, [open])
  const create = useMutation({
    mutationFn: () =>
      unwrap(api.POST('/api/admin/brain-score/sets', { body: { title: title.trim() } })),
    meta: { success: 'Set created.', errorShownInline: true },
    onSuccess: (created) => {
      void queryClient.invalidateQueries({ queryKey: SETS_PREFIX })
      void queryClient.invalidateQueries({ queryKey: brainScoreKeys.summary })
      onClose()
      void router.navigate({ href: `/knowledge/score/${created.id}` })
    },
  })
  const server = placeErrors(create.error, { title: [] })
  const close = () => {
    create.reset()
    onClose()
  }
  return (
    <DialogShell
      open={open}
      title="New set"
      initialFocusId={nameId}
      error={server.rest}
      onDismiss={close}
      dirty={title !== ''}
      actions={
        <>
          <Button variant="invisible" onClick={close} disabled={create.isPending}>
            Cancel
          </Button>
          <Button
            variant="primary"
            disabled={create.isPending}
            disabledReason={title.trim() ? undefined : 'Enter a name first.'}
            onClick={() => create.mutate()}
          >
            {create.isPending ? 'Creating…' : 'Create'}
          </Button>
        </>
      }
    >
      <FormGroup state={server.at('title') ? 'error' : 'default'}>
        <Label htmlFor={nameId}>Name</Label>
        <TextInput
          id={nameId}
          value={title}
          maxLength={200}
          onValueChange={setTitle}
          onKeyDown={(event) => {
            if (event.key === 'Enter' && title.trim() && !create.isPending) create.mutate()
          }}
        />
        {server.at('title') && <FormGroup.Error role="alert">{server.at('title')}</FormGroup.Error>}
      </FormGroup>
    </DialogShell>
  )
}

export function RenameSetDialog({
  api,
  set,
  open,
  onClose,
}: {
  api: ApiClient
  set: SetRecord
  open: boolean
  onClose: () => void
}) {
  const refresh = useRefreshSet(set.id)
  const nameId = useId()
  const [title, setTitle] = useState(set.title)
  useEffect(() => {
    if (open) setTitle(set.title)
  }, [open, set.title])
  const rename = useMutation({
    mutationFn: () =>
      unwrap(
        api.PATCH('/api/admin/brain-score/sets/{set_id}', {
          params: { path: { set_id: set.id } },
          body: { title: title.trim() },
        }),
      ),
    meta: { success: 'Set renamed.', errorShownInline: true },
    onSuccess: () => {
      refresh()
      onClose()
    },
  })
  const server = placeErrors(rename.error, { title: [] })
  const close = () => {
    rename.reset()
    onClose()
  }
  const submit = () => {
    if (title.trim() && !rename.isPending) rename.mutate()
  }
  return (
    <DialogShell
      open={open}
      title="Rename set"
      initialFocusId={nameId}
      error={server.rest}
      onDismiss={close}
      dirty={title !== set.title}
      actions={
        <>
          <Button variant="invisible" onClick={close} disabled={rename.isPending}>
            Cancel
          </Button>
          <Button
            variant="primary"
            disabled={rename.isPending}
            disabledReason={title.trim() ? undefined : 'Enter a name first.'}
            onClick={submit}
          >
            {rename.isPending ? 'Saving…' : 'Save'}
          </Button>
        </>
      }
    >
      <FormGroup state={server.at('title') ? 'error' : 'default'}>
        <Label htmlFor={nameId}>Name</Label>
        <TextInput
          id={nameId}
          value={title}
          maxLength={200}
          onValueChange={setTitle}
          onKeyDown={(event) => {
            if (event.key === 'Enter') submit()
          }}
        />
        {server.at('title') && <FormGroup.Error role="alert">{server.at('title')}</FormGroup.Error>}
      </FormGroup>
    </DialogShell>
  )
}

export function ArchiveSetConfirm({
  api,
  set,
  open,
  onClose,
}: {
  api: ApiClient
  set: SetRecord
  open: boolean
  onClose: () => void
}) {
  const router = useRouter()
  const refresh = useRefreshSet(set.id)
  const archive = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST('/api/admin/brain-score/sets/{set_id}/archive', {
          params: { path: { set_id: set.id } },
        }),
      ),
    meta: { success: 'Set archived.', errorShownInline: true },
    onSuccess: () => {
      refresh()
      onClose()
      void router.navigate({ href: '/knowledge/score' })
    },
  })
  const close = () => {
    archive.reset()
    onClose()
  }
  return (
    <ConfirmAction
      open={open}
      tone="danger"
      title={`Archive ${set.title}?`}
      body="It leaves Brain Score and the Brain menu. Its runs stay on record, and you can unarchive it from the Archived list."
      confirmLabel="Archive"
      busyLabel="Archiving…"
      busy={archive.isPending}
      error={archive.error ? humanError(archive.error) : undefined}
      onCancel={close}
      onConfirm={() => archive.mutate()}
    />
  )
}

export function RemovePersonConfirm({
  api,
  setId,
  persona,
  onClose,
}: {
  api: ApiClient
  setId: string
  persona: SetPersona | null
  onClose: () => void
}) {
  const refresh = useRefreshSet(setId)
  const name = persona ? personaName(persona) : ''
  const remove = useMutation({
    mutationFn: (personaId: string) =>
      unwrap(
        api.DELETE('/api/admin/brain-score/personas/{persona_id}', {
          params: { path: { persona_id: personaId } },
        }),
      ),
    meta: { success: `${name} removed.`, errorShownInline: true },
    onSuccess: () => {
      refresh()
      onClose()
    },
  })
  const close = () => {
    remove.reset()
    onClose()
  }
  return (
    <ConfirmAction
      open={persona !== null}
      tone="danger"
      title={`Remove ${name}?`}
      body="Later runs leave them out. Past runs keep their answers."
      confirmLabel="Remove"
      busyLabel="Removing…"
      busy={remove.isPending}
      error={remove.error ? humanError(remove.error) : undefined}
      onCancel={close}
      onConfirm={() => persona && remove.mutate(persona.id)}
    />
  )
}

export function AddPersonDialog({
  api,
  setId,
  personas,
  open,
  onClose,
}: {
  api: ApiClient
  setId: string
  personas: SetPersona[]
  open: boolean
  onClose: () => void
}) {
  const queryClient = useQueryClient()
  const refresh = useRefreshSet(setId)
  const pickerId = useId()
  const [picked, setPicked] = useState<PersonOption | null>(null)
  const [added, setAdded] = useState<SetPersona | null>(null)
  useEffect(() => {
    if (open) {
      setPicked(null)
      setAdded(null)
    }
  }, [open])
  const add = useMutation({
    mutationFn: (person: PersonOption) =>
      unwrap(
        api.POST('/api/admin/brain-score/sets/{set_id}/personas', {
          params: { path: { set_id: setId } },
          body: { user_id: person.id },
        }),
      ),
    meta: {
      success: (data: unknown) => `${personaName(data as SetPersona)} added.`,
      errorShownInline: true,
    },
    onSuccess: (persona) => {
      refresh()
      if (persona.run_blocked_reason) setAdded(persona)
      else onClose()
    },
  })
  const close = () => {
    add.reset()
    onClose()
  }
  const forbidden = isForbiddenError(add.error)
  const server = placeErrors(forbidden ? null : add.error, {
    user_id: ['persona_exists', 'persona_inactive', 'persona_not_a_person', 'user_not_found'],
  })
  const error =
    forbidden && add.variables
      ? `You may not view as ${personLabel(add.variables)}, so you can't add them.`
      : server.rest
  const search = (term: string): Promise<PersonOption[]> =>
    queryClient.fetchQuery(peopleQuery(api, term)).then((people) =>
      people.map((person) => ({
        id: person.user_id,
        email: person.email ?? '',
        name: person.name,
      })),
    )
  if (added) {
    return (
      <DialogShell
        open={open}
        title="Add a person"
        onDismiss={close}
        actions={
          <Button variant="primary" onClick={close}>
            Done
          </Button>
        }
      >
        <Note tone="warn" heading={`${personaName(added)} is left out of runs`}>
          {added.run_blocked_reason}
        </Note>
      </DialogShell>
    )
  }
  return (
    <DialogShell
      open={open}
      title="Add a person"
      initialFocusId={pickerId}
      error={error}
      onDismiss={close}
      dirty={picked !== null}
      actions={
        <>
          <Button variant="invisible" onClick={close} disabled={add.isPending}>
            Cancel
          </Button>
          <Button
            variant="primary"
            disabled={add.isPending}
            disabledReason={picked ? undefined : 'Pick a person first.'}
            onClick={() => picked && add.mutate(picked)}
          >
            {add.isPending ? 'Adding…' : 'Add'}
          </Button>
        </>
      }
    >
      <FormGroup state={server.at('user_id') ? 'error' : 'default'}>
        <Label htmlFor={pickerId}>Person</Label>
        <PersonPicker
          id={pickerId}
          source="brain-score-people"
          search={search}
          browse
          value={picked}
          onChange={(person) => {
            add.reset()
            setPicked(person)
          }}
          taken={(person) =>
            personas.some((persona) => persona.user_id === person.id) ? 'Already in this set' : null
          }
        />
        {server.at('user_id') && (
          <FormGroup.Error role="alert">{server.at('user_id')}</FormGroup.Error>
        )}
      </FormGroup>
    </DialogShell>
  )
}

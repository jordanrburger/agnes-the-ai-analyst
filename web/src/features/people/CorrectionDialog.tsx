import { Button, FormGroup, Label, Select, Textarea, TextInput } from '@keboola/design'
import { useMutation } from '@tanstack/react-query'
import { useId, useState, type ReactNode } from 'react'
import { placeErrors } from '../../api/errorMessages'
import { ApiError } from '../../api/errors'
import { currentBrand } from '../../brand'
import { Timestamp } from '../../patterns'
import { DialogShell } from '../../patterns/DialogShell'
import { peopleApi } from './api'
import { personName, type CorrectionField, type DirectoryPerson } from './model'

const FIELDS: { value: CorrectionField; label: string }[] = [
  { value: 'manager', label: 'Reports to' },
  { value: 'unit', label: 'Unit' },
  { value: 'title', label: 'Title' },
  { value: 'name', label: 'Name' },
  { value: 'other', label: 'Something else' },
]

function namedByAccount(person: DirectoryPerson): boolean {
  if (!person.user_id) return false
  return person.in_directory ? person.field_sources?.name === 'account' : Boolean(person.name)
}

function fieldsFor(person: DirectoryPerson): { value: CorrectionField; label: string }[] {
  return namedByAccount(person) ? FIELDS.filter((item) => item.value !== 'name') : FIELDS
}

const PROPOSED_MAX = 200
const NOTE_MAX = 500

export const CORRECTION_SENT_MESSAGE =
  'Reported. An admin will review it, and you get an Inbox update when it is decided.'

export const CORRECTION_LIMIT_MESSAGE = 'You sent 10 reports today; try again tomorrow.'

const PLACEHOLDERS: Record<CorrectionField, string> = {
  manager: 'Email of the person they report to',
  unit: 'Finance / Controlling',
  title: 'Financial controller',
  name: 'Their full name',
  other: 'What should it say?',
}

function current(person: DirectoryPerson, field: CorrectionField): string {
  if (field === 'manager') return person.manager_email ?? ''
  if (field === 'unit') return (person.unit_path ?? []).join(' / ') || (person.unit ?? '')
  if (field === 'title') return person.title ?? ''
  if (field === 'name') return person.name ?? ''
  return ''
}

const FIELD_NOUN: Record<CorrectionField, string> = {
  manager: 'Manager',
  unit: 'Unit',
  title: 'Title',
  name: 'Name',
  other: '',
}

const SOURCE_KEY: Partial<Record<CorrectionField, string>> = {
  manager: 'manager_email',
  unit: 'unit',
  title: 'title',
  name: 'name',
}

export function sourcePhrase(source: string): string {
  if (source === 'admin') return 'an admin edit'
  if (source === 'account') return `the ${currentBrand().full} account`
  if (source.startsWith('sync:')) return `the ${source.slice(5)} sync`
  return `the ${source} import`
}

function readVerb(source: string): string {
  return source.startsWith('sync:') ? 'read' : 'updated'
}

export function fieldOrigin(person: DirectoryPerson, field: CorrectionField): ReactNode {
  const key = SOURCE_KEY[field]
  if (!key || !person.in_directory) return null
  const source = person.field_sources?.[key] ?? person.source
  if (!source) return null
  const phrase = sourcePhrase(source)
  const noun = FIELD_NOUN[field]
  if (source === 'admin' || source === 'account' || !person.updated_at)
    return `${noun} comes from ${phrase}.`
  return (
    <>
      {noun} comes from {phrase}, {readVerb(source)} <Timestamp value={person.updated_at} />.
    </>
  )
}

export function CorrectionDialog({
  person,
  open,
  onClose,
}: {
  person: DirectoryPerson
  open: boolean
  onClose: () => void
}) {
  const fieldId = useId()
  const proposedId = useId()
  const noteId = useId()
  const [field, setField] = useState<CorrectionField>('manager')
  const [proposed, setProposed] = useState('')
  const [note, setNote] = useState('')
  const send = useMutation({
    mutationFn: () =>
      peopleApi.reportCorrection({
        about_email: person.email,
        field,
        proposed: proposed.trim(),
        note: note.trim() === '' ? null : note.trim(),
      }),
    meta: { success: { inPlace: true }, errorShownInline: true },
  })
  const reset = () => {
    setField('manager')
    setProposed('')
    setNote('')
    send.reset()
  }
  const close = () => {
    reset()
    onClose()
  }
  const limited = send.error instanceof ApiError && send.error.status === 429
  const server = placeErrors(limited ? null : send.error, {
    proposed: ['correction_not_applicable'],
    note: [],
  })
  const now = current(person, field)
  const origin = fieldOrigin(person, field)
  const trimmed = proposed.trim()
  const reason =
    trimmed === ''
      ? 'Say what it should be.'
      : trimmed === now
        ? 'That is what the directory already says.'
        : undefined
  if (send.isSuccess) {
    return (
      <DialogShell
        open={open}
        title="Report a correction"
        body={CORRECTION_SENT_MESSAGE}
        onDismiss={close}
        actions={
          <Button variant="primary" onClick={close}>
            Close
          </Button>
        }
      />
    )
  }
  return (
    <DialogShell
      open={open}
      title="Report a correction"
      body={`Tell the admins what is wrong on ${personName(person)}’s card. They check it and fix the directory.${
        person.manager_email ? ' Their manager is told too and can confirm it.' : ''
      }`}
      initialFocusId={proposedId}
      dirty={trimmed !== '' || note.trim() !== ''}
      error={limited ? CORRECTION_LIMIT_MESSAGE : server.rest}
      onDismiss={close}
      actions={
        <>
          <Button variant="invisible" onClick={close} disabled={send.isPending}>
            Cancel
          </Button>
          <Button
            variant="primary"
            disabled={send.isPending || reason !== undefined}
            disabledReason={reason}
            onClick={() => send.mutate()}
          >
            {send.isPending ? 'Sending…' : 'Save'}
          </Button>
        </>
      }
    >
      <FormGroup>
        <Label htmlFor={fieldId}>What is wrong</Label>
        <Select
          id={fieldId}
          items={fieldsFor(person)}
          value={field}
          onValueChange={(value) => {
            const next = FIELDS.find((item) => item.value === value)
            if (next) setField(next.value)
          }}
        />
        {now && <FormGroup.Help>{`Now: ${now}`}</FormGroup.Help>}
        {origin && <FormGroup.Help>{origin}</FormGroup.Help>}
      </FormGroup>
      <FormGroup state={server.at('proposed') ? 'error' : 'default'}>
        <Label htmlFor={proposedId}>What it should be</Label>
        <TextInput
          id={proposedId}
          value={proposed}
          maxLength={PROPOSED_MAX}
          placeholder={PLACEHOLDERS[field]}
          onValueChange={setProposed}
        />
        {server.at('proposed') && (
          <FormGroup.Error role="alert">{server.at('proposed')}</FormGroup.Error>
        )}
      </FormGroup>
      <FormGroup state={server.at('note') ? 'error' : 'default'}>
        <Label htmlFor={noteId}>Note for the admins</Label>
        <Textarea
          id={noteId}
          value={note}
          minRows={3}
          maxLength={NOTE_MAX}
          placeholder="Optional: where you know it from"
          onValueChange={setNote}
        />
        <FormGroup.Help>
          {person.manager_email
            ? 'Only the admins read the note. Their manager sees your name and what you propose.'
            : 'Only the admins read the note.'}
        </FormGroup.Help>
        {server.at('note') && <FormGroup.Error role="alert">{server.at('note')}</FormGroup.Error>}
      </FormGroup>
    </DialogShell>
  )
}

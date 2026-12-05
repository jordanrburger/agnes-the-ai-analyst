import { Button, FormGroup, Label } from '@keboola/design'
import { useId, useState } from 'react'
import { DialogShell } from '../../patterns/DialogShell'
import { PersonPicker, type PersonOption } from '../../patterns/PersonPicker'
import { peopleApi } from './api'
import type { PeopleSearchResponse } from './model'
import type { AgentContact } from './placeApi'

export interface BackupPersonDialogProps {
  open: boolean
  ownerUserId: string
  current: AgentContact | null
  saving: boolean
  error: string | undefined
  onSave: (person: AgentContact | null) => void
  onClose: () => void
}

const toOption = (person: AgentContact): PersonOption => ({
  id: person.user_id,
  email: person.email,
  name: person.name,
})

const SHOWN = 20
const PAGE = 50
const PAGES = 5

async function searchPeople(term: string): Promise<PersonOption[]> {
  const options: PersonOption[] = []
  let cursor: string | null = null
  for (let page = 0; page < PAGES && options.length < SHOWN; page += 1) {
    const found: PeopleSearchResponse = await peopleApi.search({ q: term, limit: PAGE, cursor })
    for (const row of found.data)
      if (row.kind === 'person' && row.user_id && row.email && row.status !== 'deactivated')
        options.push({ id: row.user_id, email: row.email, name: row.name })
    cursor = found.has_more ? found.next_cursor : null
    if (!cursor) break
  }
  return options.slice(0, SHOWN)
}

export function BackupPersonDialog({
  open,
  ownerUserId,
  current,
  saving,
  error,
  onSave,
  onClose,
}: BackupPersonDialogProps) {
  const fieldId = useId()
  const [picked, setPicked] = useState<PersonOption | null | undefined>(undefined)
  if (!open && picked !== undefined) setPicked(undefined)
  const shown = picked === undefined ? (current ? toOption(current) : null) : picked
  const changed = picked !== undefined && (picked?.id ?? null) !== (current?.user_id ?? null)
  const close = () => {
    setPicked(undefined)
    onClose()
  }
  const save = () =>
    onSave(shown ? { user_id: shown.id, email: shown.email, name: shown.name ?? null } : null)
  return (
    <DialogShell
      open={open}
      title="Change backup"
      body="The backup answers for the agent when its owner cannot. Pick a colleague, or clear the field for no backup."
      initialFocusId={fieldId}
      dirty={changed}
      error={error}
      onDismiss={close}
      actions={
        <>
          <Button variant="invisible" onClick={close} disabled={saving}>
            Cancel
          </Button>
          <Button
            variant="primary"
            disabled={saving || !changed}
            disabledReason={saving || changed ? undefined : 'Pick a different one first.'}
            onClick={save}
          >
            {saving ? 'Saving…' : 'Save'}
          </Button>
        </>
      }
    >
      <FormGroup>
        <Label htmlFor={fieldId}>Backup</Label>
        <PersonPicker
          id={fieldId}
          source="agent-backup-people"
          search={searchPeople}
          value={shown}
          onChange={setPicked}
          taken={(person) =>
            person.id === ownerUserId ? 'The owner can’t be the agent’s own backup.' : null
          }
          placeholder={shown ? undefined : 'Search colleagues'}
          browse
          disabled={saving}
        />
      </FormGroup>
    </DialogShell>
  )
}

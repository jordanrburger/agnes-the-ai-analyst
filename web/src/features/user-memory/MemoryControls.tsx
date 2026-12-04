import { AppLink } from '../../patterns/AppLink'
import { Button, Label, RadioGroup, Textarea } from '@keboola/design'
import { useId, useState } from 'react'
import type { WriteMode } from './api'
import { useBrand } from '../../brand'

const options = (
  brand: string,
): ReadonlyArray<{ mode: WriteMode; label: string; description: string }> => [
  {
    mode: 'propose',
    label: 'Ask before saving',
    description: `${brand} proposes a note under its answer; nothing is saved until you click Save.`,
  },
  {
    mode: 'auto',
    label: 'Save automatically',
    description: `${brand} saves what you tell it right away and shows it under the answer, with Undo and Edit.`,
  },
  {
    mode: 'off',
    label: "Don't remember",
    description: `${brand} won't suggest notes or use the ones below.`,
  },
]

export function MemoryModeChoice({
  mode,
  saving,
  onModeChange,
}: {
  mode: WriteMode
  saving: boolean
  onModeChange: (mode: WriteMode) => void
}) {
  const brand = useBrand()
  return (
    <RadioGroup<WriteMode>
      variant="radio-block"
      orientation="vertical"
      aria-label="Remember things about me"
      value={mode}
      disabled={saving}
      onValueChange={(next) => {
        if (next !== mode) onModeChange(next)
      }}
    >
      {options(brand.full).map((option) => (
        <RadioGroup.Item key={option.mode} value={option.mode} description={option.description}>
          {option.label}
        </RadioGroup.Item>
      ))}
    </RadioGroup>
  )
}

export function AddNoteForm({
  adding,
  onAdd,
}: {
  adding: boolean
  onAdd: (content: string) => Promise<unknown>
}) {
  const brand = useBrand()
  const noteId = useId()
  const [draft, setDraft] = useState('')
  const text = draft.trim()

  const submit = () => {
    if (text === '') {
      document.getElementById(noteId)?.focus()
      return
    }
    if (adding) return
    const submitted = text
    onAdd(submitted).then(
      () => setDraft((current) => (current.trim() === submitted ? '' : current)),
      () => undefined,
    )
  }

  return (
    <div className="tw:flex tw:flex-col tw:gap-2">
      <Label htmlFor={noteId}>Add a note</Label>
      <Textarea
        id={noteId}
        value={draft}
        onValueChange={setDraft}
        minRows={2}
        maxRows={6}
        placeholder={`Something ${brand.full} should know about you, for example: I report in CZK.`}
      />
      <div>
        <Button type="button" variant="primary" size="small" disabled={adding} onClick={submit}>
          {adding ? 'Adding…' : 'Add'}
        </Button>
      </div>
    </div>
  )
}

export function StartConversationLink() {
  return (
    <Button asChild variant="primary" size="small">
      <AppLink href="/chat">Start a conversation</AppLink>
    </Button>
  )
}

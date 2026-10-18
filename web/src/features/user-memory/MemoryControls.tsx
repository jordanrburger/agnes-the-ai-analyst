import { Button, Label, RadioGroup, Textarea } from '@keboola/design'
import { useId, useState } from 'react'
import type { WriteMode } from './api'

const OPTIONS: ReadonlyArray<{ mode: WriteMode; label: string; description: string }> = [
  {
    mode: 'propose',
    label: 'Ask before saving',
    description: 'Agnes proposes a note under its answer; nothing is saved until you click Save.',
  },
  {
    mode: 'auto',
    label: 'Save automatically',
    description:
      'Agnes saves what you tell it right away and shows it under the answer, with Undo and Edit.',
  },
  {
    mode: 'off',
    label: "Don't remember",
    description: "Agnes won't suggest notes or use the ones below.",
  },
]

export interface MemoryControlsProps {
  mode: WriteMode
  savingSetting: boolean
  onModeChange: (mode: WriteMode) => void
  adding: boolean
  onAdd: (content: string) => Promise<unknown>
}

export function MemoryControls({
  mode,
  savingSetting,
  onModeChange,
  adding,
  onAdd,
}: MemoryControlsProps) {
  const choiceId = useId()
  const noteId = useId()
  const [draft, setDraft] = useState('')
  const text = draft.trim()

  const choose = (next: WriteMode) => {
    if (next !== mode) onModeChange(next)
  }

  const submit = () => {
    if (text === '' || adding) return
    const submitted = text
    onAdd(submitted).then(
      () => setDraft((current) => (current.trim() === submitted ? '' : current)),
      () => undefined,
    )
  }

  return (
    <div className="tw:flex tw:flex-col tw:gap-4 tw:mb-6">
      <div className="tw:flex tw:flex-col tw:gap-2">
        <Label id={choiceId}>Remember things about me</Label>
        <RadioGroup<WriteMode>
          variant="radio-block"
          orientation="vertical"
          aria-labelledby={choiceId}
          value={mode}
          disabled={savingSetting}
          onValueChange={choose}
        >
          {OPTIONS.map((option) => (
            <RadioGroup.Item key={option.mode} value={option.mode} description={option.description}>
              {option.label}
            </RadioGroup.Item>
          ))}
        </RadioGroup>
      </div>
      <div className="tw:flex tw:flex-col tw:gap-2">
        <Label htmlFor={noteId}>Add a note</Label>
        <Textarea
          id={noteId}
          value={draft}
          onValueChange={setDraft}
          minRows={2}
          maxRows={6}
          placeholder="Something Agnes should know about you, for example: I report in CZK."
        />
        <div>
          <Button
            type="button"
            variant="primary"
            size="small"
            disabled={text === '' || adding}
            onClick={submit}
          >
            Add
          </Button>
        </div>
      </div>
    </div>
  )
}

export function StartConversationLink() {
  return (
    <Button asChild variant="primary" size="small">
      <a href="/chat">Start a conversation</a>
    </Button>
  )
}

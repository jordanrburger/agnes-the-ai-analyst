import { Button, Label, RadioGroup, Switch, Textarea } from '@keboola/design'
import { useEffect, useId, useRef, useState } from 'react'
import type { WriteMode } from './api'

type OnMode = Exclude<WriteMode, 'off'>

const OFF_TEXT = "Agnes won't suggest notes or use the ones below."
const PROPOSE_TEXT =
  'Agnes proposes a note under its answer; nothing is saved until you click Save.'
const AUTO_TEXT =
  'Agnes saves what you tell it right away and shows it under the answer, with Undo and Edit.'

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
  const switchId = useId()
  const choiceId = useId()
  const noteId = useId()
  const [draft, setDraft] = useState('')
  const text = draft.trim()
  const remembering = mode !== 'off'
  const lastOn = useRef<OnMode>(mode === 'off' ? 'propose' : mode)

  useEffect(() => {
    if (mode !== 'off') lastOn.current = mode
  }, [mode])

  const toggle = (on: boolean) => onModeChange(on ? lastOn.current : 'off')
  const choose = (next: OnMode) => {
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
      <div className="tw:flex tw:flex-col tw:gap-1">
        <div className="tw:flex tw:items-center tw:gap-3">
          <Switch
            id={switchId}
            size="small"
            aria-label="Remember things about me"
            checked={remembering}
            disabled={savingSetting}
            onCheckedChange={toggle}
          />
          <Label htmlFor={switchId}>Remember things about me</Label>
          <span className="tw:text-sm tw:text-muted-foreground">{remembering ? 'On' : 'Off'}</span>
        </div>
        {!remembering && <p className="tw:text-sm tw:text-muted-foreground">{OFF_TEXT}</p>}
      </div>
      {remembering && (
        <div className="tw:flex tw:flex-col tw:gap-2">
          <Label id={choiceId}>How Agnes saves notes</Label>
          <RadioGroup<OnMode>
            variant="radio-block"
            aria-labelledby={choiceId}
            value={mode}
            disabled={savingSetting}
            onValueChange={choose}
          >
            <RadioGroup.Item value="propose" description={PROPOSE_TEXT}>
              Ask before saving
            </RadioGroup.Item>
            <RadioGroup.Item value="auto" description={AUTO_TEXT}>
              Save automatically
            </RadioGroup.Item>
          </RadioGroup>
        </div>
      )}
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

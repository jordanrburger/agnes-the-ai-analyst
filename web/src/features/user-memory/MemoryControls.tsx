import { Button, Label, Switch, Textarea } from '@keboola/design'
import { useId, useState } from 'react'

const CAPTURE_TEXT =
  ' When your organization has turned it on, Agnes also proposes notes from your finished chats and the Claude Code sessions you upload; each one waits for you here.'
const ON_TEXT = `Agnes may suggest notes during a conversation. Nothing is kept until you save it.${CAPTURE_TEXT}`
const OFF_TEXT = "Agnes won't suggest notes or use the ones below."
const AUTO_TEXT = `Agnes keeps notes about you during a conversation without asking. You can edit or remove them below.${CAPTURE_TEXT}`

export interface MemoryControlsProps {
  remembering: boolean
  automatic: boolean
  savingSetting: boolean
  onRememberingChange: (on: boolean) => void
  adding: boolean
  onAdd: (content: string) => Promise<unknown>
}

export function MemoryControls({
  remembering,
  automatic,
  savingSetting,
  onRememberingChange,
  adding,
  onAdd,
}: MemoryControlsProps) {
  const switchId = useId()
  const noteId = useId()
  const [draft, setDraft] = useState('')
  const text = draft.trim()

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
            onCheckedChange={onRememberingChange}
          />
          <Label htmlFor={switchId}>Remember things about me</Label>
          <span className="tw:text-sm tw:text-muted-foreground">{remembering ? 'On' : 'Off'}</span>
        </div>
        <p className="tw:text-sm tw:text-muted-foreground">
          {remembering ? (automatic ? AUTO_TEXT : ON_TEXT) : OFF_TEXT}
        </p>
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

import { Button, FormGroup, Label, TextInput } from '@keboola/design'
import { Sparkles } from '@keboola/design/icons'
import { useId, useState, type SyntheticEvent } from 'react'
import { askInChat } from '../../patterns/askHandoff'
import { hostedIn } from '../../patterns/leaveGuard'

hostedIn('DialogShell')

export const trackPrompt = (subject: string) =>
  `Build a live number for my Home that tracks ${subject}`

export function AskToTrack({
  brand,
  initial,
  onCancel,
}: {
  brand: string
  initial: string
  onCancel: () => void
}) {
  const id = useId()
  const [subject, setSubject] = useState(initial)
  const [starting, setStarting] = useState(false)
  const what = subject.trim()
  const submit = (event: SyntheticEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (!what || starting) return
    setStarting(true)
    void askInChat(trackPrompt(what), [], undefined, true).then((sent) => {
      if (!sent) setStarting(false)
    })
  }
  return (
    <form className="tw:flex tw:flex-col tw:gap-2" onSubmit={submit} aria-busy={starting}>
      <FormGroup>
        <Label htmlFor={id}>What number do you want to follow?</Label>
        <TextInput
          id={id}
          autoFocus
          value={subject}
          maxLength={300}
          disabled={starting}
          placeholder="For example: weekly sales by region, or open support tickets"
          onValueChange={setSubject}
        />
        <FormGroup.Help>
          {starting
            ? `Opening a chat where ${brand} starts setting it up…`
            : `${brand} opens a chat, sets the number up from data you can see and tells you when it is ready to pin.`}
        </FormGroup.Help>
      </FormGroup>
      <div className="tw:flex tw:justify-end tw:gap-2">
        <Button variant="invisible" disabled={starting} onClick={onCancel}>
          Cancel
        </Button>
        <Button
          variant="primary"
          type="submit"
          disabled={!what}
          disabledReason="Type what you want to follow first"
          isLoading={starting}
        >
          <Sparkles size={14} aria-hidden />
          {starting ? 'Starting…' : `Ask ${brand}`}
        </Button>
      </div>
    </form>
  )
}

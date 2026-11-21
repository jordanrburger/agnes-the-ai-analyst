import { Button, FormGroup, Label, Textarea, TextInput } from '@keboola/design'
import { useId, useState } from 'react'
import { askInChat } from '../../patterns/askHandoff'
import { hostedIn } from '../../patterns/leaveGuard'

hostedIn('SidePanel')

function sentence(text: string): string {
  const trimmed = text.trim().replace(/[.!?]+$/, '')
  const lower = /^[A-Z][a-z]/.test(trimmed)
  return lower ? trimmed.charAt(0).toLowerCase() + trimmed.slice(1) : trimmed
}

export function draftMessage(name: string, headline?: string): string {
  return headline
    ? `Hi, quick heads-up on ${name}: ${sentence(headline)}. Could you take a look and tell me what is behind it?`
    : `Hi, could you take a look at ${name} and tell me how it is doing?`
}

export function sendPrompt(who: string, draft: string, about: string): string {
  return [
    `Send this message on Slack to ${who.trim()}. Show me the final message and wait for my approval before you send it.`,
    '',
    draft.trim(),
    '',
    `(${about})`,
  ].join('\n')
}

export function TellSomeone({
  name,
  headline,
  about,
  brand = 'Agnes',
  startOpen = false,
  message,
  whoHint = 'A person or a Slack channel',
  onCancel,
}: {
  name: string
  headline?: string
  about: string
  brand?: string
  startOpen?: boolean
  message?: string
  whoHint?: string
  onCancel?: () => void
}) {
  const id = useId()
  const [open, setOpen] = useState(startOpen)
  const [who, setWho] = useState('')
  const [draft, setDraft] = useState(() => message ?? draftMessage(name, headline))
  if (!open)
    return (
      <span className="tw:inline-flex tw:gap-2">
        <Button variant="secondary" size="small" onClick={() => setOpen(true)}>
          Draft a message
        </Button>
      </span>
    )
  const ready = who.trim().length > 0 && draft.trim().length > 0
  return (
    <form
      className="tw:flex tw:flex-col tw:gap-3"
      onSubmit={(event) => {
        event.preventDefault()
        if (ready) void askInChat(sendPrompt(who, draft, about))
      }}
    >
      <FormGroup>
        <Label htmlFor={`${id}-who`}>To</Label>
        <TextInput
          id={`${id}-who`}
          value={who}
          placeholder={whoHint}
          onChange={(event) => setWho(event.target.value)}
          autoFocus
        />
      </FormGroup>
      <FormGroup>
        <Label htmlFor={`${id}-draft`}>Message</Label>
        <Textarea
          id={`${id}-draft`}
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
        />
      </FormGroup>
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        {brand} opens this in chat and sends it on Slack only after you approve the final message.
      </p>
      <span className="tw:inline-flex tw:gap-2">
        <Button
          type="submit"
          variant="primary"
          size="small"
          disabledReason={
            ready ? undefined : who.trim() ? 'Write the message first.' : 'Say who should get it.'
          }
        >
          Continue in chat
        </Button>
        <Button
          type="button"
          variant="invisible"
          size="small"
          onClick={() => (onCancel ? onCancel() : setOpen(false))}
        >
          Cancel
        </Button>
      </span>
    </form>
  )
}

export function adminMessage(agent: string, problem: string): string {
  return `Hi, my agent ${agent} is stuck: ${sentence(problem)}. Only an admin can fix this. Could you take a look, or tell me what to use instead?`
}

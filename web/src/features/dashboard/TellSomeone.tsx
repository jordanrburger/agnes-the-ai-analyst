import { Button, FormGroup, Label, Textarea, TextInput } from '@keboola/design'
import { useId, useRef, useState } from 'react'
import { askInChat } from '../../patterns/askHandoff'
import { hostedIn } from '../../patterns/leaveGuard'
import { currentBrand } from '../../brand'

hostedIn('SidePanel')

function sentence(text: string): string {
  return text.trim().replace(/[.!?]+["')\]]*$/, '')
}

export function draftMessage(name: string, headline?: string, to?: string): string {
  const first = to?.trim().split(/\s+/)[0]
  const hello = first && /^\p{Lu}[\p{L}'-]*$/u.test(first) ? `Hi ${first}` : 'Hi'
  if (headline && sentence(headline) !== name.trim())
    return `${hello}, a heads-up on ${name}. ${sentence(headline)}. Do you know what’s behind it?`
  if (headline) return `${hello}, a heads-up. ${sentence(headline)}. Do you know what’s behind it?`
  return `${hello}, could you take a look at ${name} and tell me how it’s doing?`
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
  to = '',
  brand = currentBrand().full,
  message,
  whoHint = 'Slack name or #channel',
  onCancel,
}: {
  name: string
  headline?: string
  about: string
  to?: string
  brand?: string
  message?: string
  whoHint?: string
  onCancel: () => void
}) {
  const id = useId()
  const [who, setWho] = useState(to)
  const [draft, setDraft] = useState(() => message ?? draftMessage(name, headline, to))
  const [edited, setEdited] = useState(false)
  const [missing, setMissing] = useState<string | null>(null)
  const whoField = useRef<HTMLInputElement>(null)
  return (
    <form
      className="tw:flex tw:flex-col tw:gap-3"
      aria-label={`Tell someone about ${name}`}
      onSubmit={(event) => {
        event.preventDefault()
        if (!who.trim()) {
          setMissing('Say who should hear about this.')
          whoField.current?.focus()
          return
        }
        if (!draft.trim()) {
          setMissing('Write the message first.')
          return
        }
        void askInChat(sendPrompt(who, draft, about))
      }}
    >
      <FormGroup>
        <Label htmlFor={`${id}-who`}>To</Label>
        <TextInput
          ref={whoField}
          id={`${id}-who`}
          value={who}
          placeholder={whoHint}
          aria-invalid={missing?.startsWith('Say') || undefined}
          aria-describedby={missing ? `${id}-missing` : undefined}
          onChange={(event) => {
            setWho(event.target.value)
            setMissing(null)
            if (!edited && !message) setDraft(draftMessage(name, headline, event.target.value))
          }}
          autoFocus={!to}
        />
      </FormGroup>
      <FormGroup>
        <Label htmlFor={`${id}-draft`}>Message</Label>
        <Textarea
          id={`${id}-draft`}
          value={draft}
          minRows={4}
          onChange={(event) => {
            setDraft(event.target.value)
            setEdited(true)
            setMissing(null)
          }}
          autoFocus={!!to}
        />
      </FormGroup>
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        {brand} shows you the final message in chat and sends it on Slack only after you approve.
      </p>
      {missing && (
        <p id={`${id}-missing`} role="alert" className="tw:m-0 tw:text-sm tw:text-destructive">
          {missing}
        </p>
      )}
      <span className="tw:flex tw:flex-wrap tw:items-center tw:gap-2">
        <Button type="submit" variant="primary" size="small">
          Review in chat
        </Button>
        <Button type="button" variant="invisible" size="small" onClick={onCancel}>
          Cancel
        </Button>
      </span>
    </form>
  )
}

export function adminMessage(agent: string, problem: string): string {
  return `Hi, my agent ${agent} is stuck: ${sentence(problem)}. Only an admin can fix this. Could you take a look, or tell me what to use instead?`
}

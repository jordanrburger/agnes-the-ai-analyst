import { AppLink } from '../../patterns'
import { Button, FormGroup, Label, Textarea, TextInput } from '@keboola/design'
import { useEffect, useId, useState } from 'react'
import { ApiError } from '../../api/errors'
import { DialogShell } from '../../patterns/DialogShell'
import { builderRetired } from './model'

export const TEMPLATE_NAME_MAX = 100
export const TEMPLATE_DESCRIPTION_MAX = 500

const COPIED = ['Role and instructions', 'Tone and greeting']
const LEFT_OUT = [
  'Data, files and memory',
  'Connections and sign-ins',
  'Schedules and runs',
  'Who it’s shared with',
]

type ErrorDetail = { code?: unknown; message?: unknown; min?: unknown }

export interface SaveTemplateProblem {
  field: 'name' | 'description' | 'instructions' | null
  text: string
}

function storeHint(message: string): string | null {
  try {
    const parsed = JSON.parse(message) as {
      checks?: Record<string, { issues?: { hint?: string }[] }>
    }
    const hints = Object.values(parsed.checks ?? {}).flatMap((c) =>
      (c.issues ?? []).map((i) => i.hint).filter((h): h is string => Boolean(h)),
    )
    return hints[0] ?? null
  } catch {
    return null
  }
}

export function saveTemplateProblem(error: Error): SaveTemplateProblem {
  const detail = (error instanceof ApiError ? error.detail : undefined) as ErrorDetail | undefined
  const code = typeof detail?.code === 'string' ? detail.code : ''
  const min = typeof detail?.min === 'number' ? detail.min : null
  if (code === 'template_description_too_short')
    return {
      field: 'description',
      text: `Describe it in a bit more detail: at least ${min ?? 60} characters, so colleagues know when to use it.`,
    }
  if (code === 'template_instructions_too_short' || code === 'agent_has_no_instructions')
    return {
      field: 'instructions',
      text: `This agent’s instructions are too short to share${min ? ` (at least ${min} characters)` : ''}. Add more in ${builderRetired() ? 'Advanced settings' : 'the builder'}, then save it again.`,
    }
  if (code === 'template_description_too_long')
    return {
      field: 'description',
      text: `Keep the description under ${TEMPLATE_DESCRIPTION_MAX} characters.`,
    }
  if (code === 'template_name_required' || code === 'template_name_too_long')
    return {
      field: 'name',
      text: `Give it a name of up to ${TEMPLATE_NAME_MAX} characters.`,
    }
  if (code === 'prior_version_pending')
    return {
      field: null,
      text: 'An earlier change is still being reviewed. Try again once the review is done.',
    }
  if (code === 'source_agent_missing')
    return {
      field: null,
      text: 'The agent this template was saved from no longer exists, so it can’t be updated from it.',
    }
  if (code === 'agent_not_found')
    return { field: null, text: 'That agent isn’t one of yours any more. Pick another one.' }
  if (code === 'group_not_shareable')
    return { field: null, text: 'You can’t share into one of those groups.' }
  const message = typeof detail?.message === 'string' ? detail.message : error.message
  return {
    field: null,
    text: storeHint(message) ?? 'The template could not be saved. Try again in a moment.',
  }
}

const sameName = (a: string, b: string) => a.trim().toLowerCase() === b.trim().toLowerCase()

export function nameClash(name: string, taken: readonly string[]): string | null {
  if (!name.trim() || !taken.some((t) => sameName(t, name))) return null
  for (let n = 2; ; n++) {
    const next = `${name.trim()} ${n}`
    if (!taken.some((t) => sameName(t, next))) return next
  }
}

export interface SaveTemplateDialogProps {
  open: boolean
  agentName: string
  takenNames?: readonly string[]
  agentRole: string
  editHref: string
  busy: boolean
  problem: SaveTemplateProblem | null
  savesFirst?: boolean
  onCancel: () => void
  onSave: (draft: { name: string; description: string }) => void
}

export function SaveTemplateDialog({
  open,
  agentName,
  takenNames = [],
  agentRole,
  editHref,
  busy,
  problem,
  savesFirst = false,
  onCancel,
  onSave,
}: SaveTemplateDialogProps) {
  const nameId = useId()
  const descriptionId = useId()
  const descriptionHintId = useId()
  const nameHintId = useId()
  const [name, setName] = useState(agentName)
  const [description, setDescription] = useState(agentRole)
  useEffect(() => {
    if (!open) return
    setName(agentName)
    setDescription(agentRole)
  }, [open, agentName, agentRole])
  const valid = name.trim().length > 0 && description.trim().length > 0
  const suggestion = nameClash(name, takenNames)
  return (
    <DialogShell
      open={open}
      title={`Save “${agentName}” as a template`}
      body="Colleagues who use it get their own agent with this role and instructions, and choose what it can reach themselves."
      initialFocusId={nameId}
      onDismiss={onCancel}
      actions={
        <>
          <Button variant="invisible" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          <Button
            onClick={() => onSave({ name: name.trim(), description: description.trim() })}
            disabled={busy}
            disabledReason={valid ? undefined : 'Enter a name and a description.'}
          >
            {busy ? 'Saving…' : 'Save template'}
          </Button>
        </>
      }
    >
      <FormGroup>
        <Label htmlFor={nameId}>Template name</Label>
        <TextInput
          id={nameId}
          value={name}
          maxLength={TEMPLATE_NAME_MAX}
          aria-describedby={suggestion ? nameHintId : undefined}
          onValueChange={setName}
        />
        {suggestion ? (
          <p id={nameHintId} className="agents-save-template__note" role="status">
            {`There’s already a template called “${name.trim()}”. A different name, like “${suggestion}”, helps people tell them apart.`}
          </p>
        ) : null}
      </FormGroup>
      <FormGroup>
        <Label htmlFor={descriptionId}>Description</Label>
        <Textarea
          id={descriptionId}
          aria-describedby={descriptionHintId}
          aria-invalid={problem?.field === 'description' || undefined}
          minRows={2}
          maxRows={5}
          maxLength={TEMPLATE_DESCRIPTION_MAX}
          value={description}
          onValueChange={setDescription}
        />
        {problem?.field === 'description' ? (
          <p id={descriptionHintId} className="agents-save-template__error" role="alert">
            {problem.text}
          </p>
        ) : (
          <p id={descriptionHintId} className="agents-save-template__note">
            What it does and when to use it. Colleagues see this before they pick it.
          </p>
        )}
      </FormGroup>
      <div className="agents-save-template__lists">
        <div>
          <strong>Copied</strong>
          <ul>
            {COPIED.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </div>
        <div>
          <strong>Left out</strong>
          <ul>
            {LEFT_OUT.map((item) => (
              <li key={item}>{item}</li>
            ))}
          </ul>
        </div>
      </div>
      <p className="agents-save-template__note">
        {savesFirst && 'Your unsaved changes are saved first. '}
        Only you can use it until you share it from Templates.
      </p>
      {problem && problem.field !== 'description' ? (
        <p className="agents-save-template__error" role="alert">
          {problem.text}
          {problem.field === 'instructions' ? (
            <>
              {' '}
              <AppLink href={editHref}>Open the builder</AppLink>
            </>
          ) : null}
        </p>
      ) : null}
    </DialogShell>
  )
}

import { Button, FormGroup, Label, Select, Textarea, TextInput } from '@keboola/design'
import { useEffect, useId, useState, type ReactNode } from 'react'
import { ApiError } from '../../api/errors'
import { DialogShell } from '../../patterns/DialogShell'
import {
  saveTemplateProblem,
  TEMPLATE_DESCRIPTION_MAX,
  TEMPLATE_NAME_MAX,
} from './SaveTemplateDialog'
import { changedFields, type TemplateDraft } from './templateModel'

export type EditField = keyof TemplateDraft

export interface EditTemplateProblem {
  field: EditField | null
  text: string
}

const NO_CATEGORY = '__none__'
const NO_TONE = '__none__'
const HINTED: readonly EditField[] = [
  'description',
  'instructions',
  'suggested_schedule',
  'suggested_data',
]
const TONES = [
  { value: 'concise', label: 'Concise' },
  { value: 'friendly', label: 'Friendly' },
  { value: 'formal', label: 'Formal' },
]

export function editTemplateProblem(error: Error): EditTemplateProblem {
  const detail =
    error instanceof ApiError ? (error.detail as { code?: unknown; min?: unknown }) : undefined
  const code = typeof detail?.code === 'string' ? detail.code : ''
  const min = typeof detail?.min === 'number' ? detail.min : null
  if (code === 'template_instructions_too_short')
    return {
      field: 'instructions',
      text: `Write a bit more: at least ${min ?? 200} characters, so the agent knows how to work.`,
    }
  if (code === 'template_schedule_invalid')
    return {
      field: 'suggested_schedule',
      text: 'Use “daily 07:00”, “every 2h” or “cron 0 7 * * 1”. Times are UTC.',
    }
  if (code === 'template_category_unknown')
    return { field: 'category', text: 'Pick one of the categories.' }
  if (code === 'template_greeting_too_long')
    return { field: 'greeting', text: 'Keep the greeting under 500 characters.' }
  if (code === 'template_suggested_schedule_prompt_too_long')
    return { field: 'suggested_schedule_prompt', text: 'Keep this under 500 characters.' }
  const base = saveTemplateProblem(error)
  return { field: base.field === 'instructions' ? 'instructions' : base.field, text: base.text }
}

export interface EditTemplateDialogProps {
  open: boolean
  initial: TemplateDraft | null
  categories: readonly string[]
  busy: boolean
  problem: EditTemplateProblem | null
  onCancel: () => void
  onSave: (changes: Partial<TemplateDraft>) => void
}

const EMPTY: TemplateDraft = {
  name: '',
  description: '',
  instructions: '',
  greeting: '',
  tone: '',
  category: '',
  suggested_schedule: '',
  suggested_schedule_prompt: '',
  suggested_data: '',
}

function Field({
  id,
  label,
  hint,
  problem,
  children,
}: {
  id: string
  label: string
  hint?: string
  problem?: string
  children: ReactNode
}) {
  return (
    <FormGroup>
      <Label htmlFor={id}>{label}</Label>
      {children}
      {problem ? (
        <p id={`${id}-hint`} className="agents-save-template__error" role="alert">
          {problem}
        </p>
      ) : hint ? (
        <p id={`${id}-hint`} className="agents-save-template__note">
          {hint}
        </p>
      ) : null}
    </FormGroup>
  )
}

export function EditTemplateDialog({
  open,
  initial,
  categories,
  busy,
  problem,
  onCancel,
  onSave,
}: EditTemplateDialogProps) {
  const base = useId()
  const id = (key: EditField) => `${base}-${key}`
  const [draft, setDraft] = useState<TemplateDraft>(initial ?? EMPTY)
  useEffect(() => {
    if (open) setDraft(initial ?? EMPTY)
  }, [open, initial])
  const set = (patch: Partial<TemplateDraft>) => setDraft((d) => ({ ...d, ...patch }))
  const changes = changedFields(initial ?? EMPTY, draft)
  const valid = draft.name.trim().length > 0 && draft.description.trim().length > 0
  const dirty = Object.keys(changes).length > 0
  const at = (field: EditField) => (problem?.field === field ? problem.text : undefined)
  const described = (field: EditField) => ({
    'aria-invalid': problem?.field === field || undefined,
    'aria-describedby':
      problem?.field === field || HINTED.includes(field) ? `${id(field)}-hint` : undefined,
  })
  const toneItems = [
    ...(initial?.tone ? [] : [{ value: NO_TONE, label: 'Not set' }]),
    ...TONES,
    ...(draft.tone && !TONES.some((t) => t.value === draft.tone)
      ? [{ value: draft.tone, label: draft.tone }]
      : []),
  ]
  return (
    <DialogShell
      open={open}
      size="large"
      title="Edit template"
      body="Agents already made from it keep their own copy."
      initialFocusId={id('name')}
      onDismiss={onCancel}
      error={problem && problem.field === null ? problem.text : undefined}
      actions={
        <>
          <Button variant="invisible" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          <Button
            onClick={() => onSave(changes)}
            disabled={busy}
            disabledReason={
              !valid
                ? 'Enter a name and a description.'
                : !dirty
                  ? 'Nothing to save yet.'
                  : undefined
            }
          >
            {busy ? 'Saving…' : 'Save'}
          </Button>
        </>
      }
    >
      <div className="agents-edit-template">
        <Field id={id('name')} label="Name" problem={at('name')}>
          <TextInput
            id={id('name')}
            value={draft.name}
            maxLength={TEMPLATE_NAME_MAX}
            {...described('name')}
            onValueChange={(name) => set({ name })}
          />
        </Field>
        <Field
          id={id('description')}
          label="Description"
          hint="What it does and when to use it. Colleagues see this before they pick it."
          problem={at('description')}
        >
          <Textarea
            id={id('description')}
            minRows={2}
            maxRows={4}
            maxLength={TEMPLATE_DESCRIPTION_MAX}
            value={draft.description}
            {...described('description')}
            onValueChange={(description) => set({ description })}
          />
        </Field>
        <Field
          id={id('instructions')}
          label="Instructions"
          hint="How the agent works. Each new agent starts with a copy."
          problem={at('instructions')}
        >
          <Textarea
            id={id('instructions')}
            minRows={8}
            maxRows={16}
            value={draft.instructions}
            {...described('instructions')}
            onValueChange={(instructions) => set({ instructions })}
          />
        </Field>
        <div className="agents-edit-template__pair">
          <Field id={id('greeting')} label="Greeting" problem={at('greeting')}>
            <TextInput
              id={id('greeting')}
              value={draft.greeting}
              maxLength={500}
              {...described('greeting')}
              onValueChange={(greeting) => set({ greeting })}
            />
          </Field>
          <Field id={id('tone')} label="Tone">
            <Select
              id={id('tone')}
              aria-label="Tone"
              items={toneItems}
              value={draft.tone || NO_TONE}
              onValueChange={(tone) => set({ tone: tone === NO_TONE ? '' : tone })}
            />
          </Field>
        </div>
        <Field id={id('category')} label="Category" problem={at('category')}>
          <Select
            id={id('category')}
            aria-label="Category"
            items={[
              { value: NO_CATEGORY, label: 'No category' },
              ...categories.map((c) => ({ value: c, label: c })),
            ]}
            value={draft.category || NO_CATEGORY}
            onValueChange={(value) => set({ category: value === NO_CATEGORY ? '' : value })}
          />
        </Field>
        <div className="agents-edit-template__pair">
          <Field
            id={id('suggested_schedule')}
            label="Suggested schedule"
            hint="Offered when someone uses it, for example “daily 07:00” or “cron 0 7 * * 1”. Times are UTC. Leave empty for none."
            problem={at('suggested_schedule')}
          >
            <TextInput
              id={id('suggested_schedule')}
              value={draft.suggested_schedule}
              {...described('suggested_schedule')}
              onValueChange={(suggested_schedule) => set({ suggested_schedule })}
            />
          </Field>
          <Field
            id={id('suggested_schedule_prompt')}
            label="What each run does"
            problem={at('suggested_schedule_prompt')}
          >
            <TextInput
              id={id('suggested_schedule_prompt')}
              value={draft.suggested_schedule_prompt}
              disabled={!draft.suggested_schedule.trim()}
              maxLength={500}
              {...described('suggested_schedule_prompt')}
              onValueChange={(suggested_schedule_prompt) => set({ suggested_schedule_prompt })}
            />
          </Field>
        </div>
        <Field
          id={id('suggested_data')}
          label="Works best with"
          hint="Names of data packages, separated by commas. Ones that exist here are attached when someone uses it, and they can remove them."
          problem={at('suggested_data')}
        >
          <TextInput
            id={id('suggested_data')}
            value={draft.suggested_data}
            {...described('suggested_data')}
            onValueChange={(suggested_data) => set({ suggested_data })}
          />
        </Field>
      </div>
    </DialogShell>
  )
}

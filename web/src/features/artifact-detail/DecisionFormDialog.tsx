import { Button, FormGroup, Label, Select, Textarea, TextInput } from '@keboola/design'
import { useId, useState } from 'react'
import { DialogShell } from '../../patterns'
import type { Decision } from './api'
import {
  DECISION_TEXT_MAX,
  DECISION_TITLE_MAX,
  NONE,
  OUTCOMES,
  isOutcome,
  replaceable,
  type DecisionForm,
} from './decisions'

export interface DecisionFormDialogProps {
  initial: DecisionForm
  decisions: Decision[]
  liveVersions: number[]
  busy: boolean
  error?: string
  onCancel: () => void
  onSave: (form: DecisionForm) => void
}

export function DecisionFormDialog({
  initial,
  decisions,
  liveVersions,
  busy,
  error,
  onCancel,
  onSave,
}: DecisionFormDialogProps) {
  const ids = {
    title: useId(),
    outcome: useId(),
    by: useId(),
    on: useId(),
    version: useId(),
    statement: useId(),
    rationale: useId(),
    replaces: useId(),
  }
  const [form, setForm] = useState(initial)
  const [problem, setProblem] = useState<string | undefined>()
  const set = <K extends keyof DecisionForm>(key: K, value: DecisionForm[K]) =>
    setForm((current) => ({ ...current, [key]: value }))
  return (
    <DialogShell
      open
      size="large"
      title={form.id ? 'Edit decision' : 'Record a decision'}
      initialFocusId={ids.title}
      error={problem ?? error}
      onDismiss={onCancel}
      actions={
        <>
          <Button variant="invisible" onClick={onCancel}>
            Cancel
          </Button>
          <Button
            disabled={busy}
            onClick={() =>
              form.title.trim() ? onSave(form) : setProblem('Give the decision a title.')
            }
          >
            {busy ? 'Saving…' : 'Save decision'}
          </Button>
        </>
      }
    >
      <div className="tw:flex tw:flex-col tw:gap-3">
        <FormGroup>
          <Label htmlFor={ids.title}>Decision</Label>
          <TextInput
            id={ids.title}
            value={form.title}
            maxLength={DECISION_TITLE_MAX}
            placeholder="One line: what was decided"
            onValueChange={(value) => set('title', value)}
          />
        </FormGroup>
        <FormGroup>
          <Label id={ids.outcome}>Outcome</Label>
          <Select
            aria-labelledby={ids.outcome}
            items={OUTCOMES}
            value={form.outcome}
            onValueChange={(value) => value && isOutcome(value) && set('outcome', value)}
          />
        </FormGroup>
        <FormGroup>
          <Label htmlFor={ids.by}>Decided by</Label>
          <TextInput
            id={ids.by}
            value={form.decidedBy}
            placeholder="e.g. CEO, product review"
            onValueChange={(value) => set('decidedBy', value)}
          />
        </FormGroup>
        <FormGroup>
          <Label htmlFor={ids.on}>Decided on</Label>
          <TextInput
            id={ids.on}
            type="date"
            value={form.decidedOn}
            onValueChange={(value) => set('decidedOn', value)}
          />
        </FormGroup>
        <FormGroup>
          <Label id={ids.version}>Version</Label>
          <Select
            aria-labelledby={ids.version}
            items={[
              { value: NONE, label: 'None' },
              ...liveVersions.map((n) => ({ value: String(n), label: `v${n}` })),
            ]}
            value={form.version}
            onValueChange={(value) => value && set('version', value)}
          />
        </FormGroup>
        <FormGroup>
          <Label htmlFor={ids.statement}>Statement (Markdown)</Label>
          <Textarea
            id={ids.statement}
            value={form.statement}
            maxLength={DECISION_TEXT_MAX}
            minRows={3}
            onValueChange={(value) => set('statement', value)}
          />
        </FormGroup>
        <FormGroup>
          <Label htmlFor={ids.rationale}>Rationale (Markdown)</Label>
          <Textarea
            id={ids.rationale}
            value={form.rationale}
            maxLength={DECISION_TEXT_MAX}
            minRows={3}
            onValueChange={(value) => set('rationale', value)}
          />
        </FormGroup>
        <FormGroup>
          <Label id={ids.replaces}>Replaces</Label>
          <Select
            aria-labelledby={ids.replaces}
            items={[
              { value: NONE, label: 'Nothing' },
              ...replaceable(decisions, form).map((d) => ({ value: d.id, label: d.title })),
            ]}
            value={form.supersedes}
            onValueChange={(value) => value && set('supersedes', value)}
          />
        </FormGroup>
      </div>
    </DialogShell>
  )
}

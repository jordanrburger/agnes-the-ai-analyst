import { Button, FormGroup, Label, RadioGroup, Textarea, TextInput } from '@keboola/design'
import { useEffect, useState } from 'react'
import { DialogShell } from '../../patterns/DialogShell'
import { Note, Timestamp } from '../../patterns'
import type { SessionAnnotation, SessionRow, SessionsFilters } from './api'
import { currentView } from './api'
import { describeView } from './format'

type ReviewState = '' | 'needs_review' | 'reviewed'
type Rating = '' | 'good' | 'bad'

interface AnnotationForm {
  tags: string
  note: string
  review: ReviewState
  rating: Rating
}

const EMPTY_FORM: AnnotationForm = { tags: '', note: '', review: '', rating: '' }
const FORM_KEYS = ['tags', 'note', 'review', 'rating'] as const

export interface AnnotationConflict {
  message: string
  current: SessionAnnotation | null
}

function parseTags(text: string): string[] {
  return text
    .split(',')
    .map((t) => t.trim())
    .filter(Boolean)
}

export function AnnotateDialog({
  row,
  busy,
  conflict,
  onCancel,
  onSave,
  onRemove,
}: {
  row: SessionRow | null
  busy: boolean
  conflict: AnnotationConflict | null
  onCancel: () => void
  onSave: (body: Record<string, unknown>) => void
  onRemove: (expected: string | null) => void
}) {
  const open = row != null
  const base = conflict ? conflict.current : (row?.annotation ?? null)
  const [form, setForm] = useState<{
    initial: AnnotationForm
    current: AnnotationForm
    rebased: boolean
  }>({
    initial: EMPTY_FORM,
    current: EMPTY_FORM,
    rebased: false,
  })
  useEffect(() => {
    if (!open) return
    const next: AnnotationForm = {
      tags: base?.tags.join(', ') ?? '',
      note: base?.note ?? '',
      review: (base?.review_state ?? '') as ReviewState,
      rating: (base?.rating ?? '') as Rating,
    }
    setForm((prev) => {
      if (!conflict) return { initial: next, current: next, rebased: false }
      const current = { ...next }
      for (const key of FORM_KEYS)
        if (prev.current[key] !== prev.initial[key])
          Object.assign(current, { [key]: prev.current[key] })
      return { initial: next, current, rebased: true }
    })
  }, [open, base, conflict])
  const { initial, current, rebased } = form
  const { tags, note, review, rating } = current
  const set =
    <K extends keyof AnnotationForm>(key: K) =>
    (value: AnnotationForm[K]) =>
      setForm((prev) => ({ ...prev, current: { ...prev.current, [key]: value } }))
  const setTags = set('tags')
  const setNote = set('note')
  const setReview = set('review')
  const setRating = set('rating')

  const version = base?.updated_at ? String(base.updated_at) : null
  const changes: Record<string, unknown> = {}
  if (parseTags(tags).join(',') !== parseTags(initial.tags).join(','))
    changes.tags = parseTags(tags)
  if (note.trim() !== initial.note.trim()) changes.note = note.trim() || null
  if (review !== initial.review) changes.review_state = review || null
  if (rating !== initial.rating) changes.rating = rating || null
  const save = () => {
    if (Object.keys(changes).length === 0 && !rebased) return onCancel()
    onSave({
      ...changes,
      ...(version ? { expected_updated_at: version } : { expect_absent: true }),
    })
  }

  return (
    <DialogShell
      open={open}
      title="Annotate session"
      initialFocusId="sessions-annotate-tags"
      onDismiss={onCancel}
      actions={
        <>
          {version && (
            <Button variant="danger" onClick={() => onRemove(version)} disabled={busy}>
              Remove annotation
            </Button>
          )}
          <Button variant="invisible" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          <Button onClick={save} disabled={busy}>
            {busy ? 'Saving…' : 'Save'}
          </Button>
        </>
      }
    >
      {conflict && (
        <Note tone="warn">
          {conflict.message} Fields you did not edit now show what is stored; your edits are kept.
          Save again to apply them.
        </Note>
      )}
      <FormGroup>
        <Label htmlFor="sessions-annotate-tags">Tags (comma separated)</Label>
        <TextInput
          id="sessions-annotate-tags"
          value={tags}
          onValueChange={setTags}
          placeholder="billing, escalation"
          disabled={busy}
        />
      </FormGroup>
      <FormGroup>
        <Label htmlFor="sessions-annotate-note">Note</Label>
        <Textarea
          id="sessions-annotate-note"
          value={note}
          onValueChange={setNote}
          placeholder="What should the next person know?"
          maxLength={4000}
          disabled={busy}
        />
      </FormGroup>
      <FormGroup>
        <Label id="sessions-annotate-review">Review</Label>
        <RadioGroup<ReviewState>
          variant="radio-block"
          aria-labelledby="sessions-annotate-review"
          value={review}
          onValueChange={setReview}
        >
          <RadioGroup.Item value="">Not looked at</RadioGroup.Item>
          <RadioGroup.Item value="needs_review">Needs review</RadioGroup.Item>
          <RadioGroup.Item value="reviewed">Reviewed</RadioGroup.Item>
        </RadioGroup>
      </FormGroup>
      <FormGroup>
        <Label id="sessions-annotate-rating">Your call</Label>
        <RadioGroup<Rating>
          variant="radio-block"
          aria-labelledby="sessions-annotate-rating"
          value={rating}
          onValueChange={setRating}
        >
          <RadioGroup.Item value="" description="Separate from the analysis verdict.">
            No call
          </RadioGroup.Item>
          <RadioGroup.Item value="good">Good</RadioGroup.Item>
          <RadioGroup.Item value="bad">Bad</RadioGroup.Item>
        </RadioGroup>
      </FormGroup>
      {base?.updated_at && (
        <p>
          Last changed by {base.updated_by_email ?? 'someone'} <Timestamp value={base.updated_at} />
        </p>
      )}
    </DialogShell>
  )
}

export function SaveViewDialog({
  open,
  filters,
  busy,
  onCancel,
  onSave,
}: {
  open: boolean
  filters: SessionsFilters
  busy: boolean
  onCancel: () => void
  onSave: (name: string) => void
}) {
  const [name, setName] = useState('')
  useEffect(() => {
    if (open) setName('')
  }, [open])

  return (
    <DialogShell
      open={open}
      title="Save view"
      body={describeView(currentView(filters))}
      initialFocusId="sessions-view-name"
      onDismiss={onCancel}
      actions={
        <>
          <Button variant="invisible" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          <Button
            onClick={() => onSave(name.trim())}
            disabled={busy}
            disabledReason={name.trim() === '' ? 'Enter a name.' : undefined}
          >
            {busy ? 'Saving…' : 'Save'}
          </Button>
        </>
      }
    >
      <FormGroup>
        <Label htmlFor="sessions-view-name">Name</Label>
        <TextInput
          id="sessions-view-name"
          value={name}
          onValueChange={setName}
          placeholder="Failed sessions, last 7 days"
          maxLength={80}
          disabled={busy}
        />
      </FormGroup>
    </DialogShell>
  )
}

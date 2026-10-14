import { Button, FormGroup, Label, RadioGroup, Textarea, TextInput } from '@keboola/design'
import { useEffect, useState } from 'react'
import { DialogShell } from '../../patterns/DialogShell'
import { Note } from '../../patterns'
import type { SessionAnnotation, SessionRow, SessionsFilters } from './api'
import { currentView } from './api'
import { describeView, fmtWhen } from './format'

type ReviewState = '' | 'needs_review' | 'reviewed'
type Rating = '' | 'good' | 'bad'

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
  const [tags, setTags] = useState('')
  const [note, setNote] = useState('')
  const [review, setReview] = useState<ReviewState>('')
  const [rating, setRating] = useState<Rating>('')
  useEffect(() => {
    if (!open) return
    setTags(base?.tags.join(', ') ?? '')
    setNote(base?.note ?? '')
    setReview((base?.review_state ?? '') as ReviewState)
    setRating((base?.rating ?? '') as Rating)
  }, [open, base])

  const version = base?.updated_at ? String(base.updated_at) : null
  const save = () =>
    onSave({
      tags: parseTags(tags),
      note: note.trim() || null,
      review_state: review || null,
      rating: rating || null,
      ...(version ? { expected_updated_at: version } : { expect_absent: true }),
    })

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
          {conflict.message} The form now shows what is stored; save again to replace it.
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
          Last changed by {base.updated_by_email ?? 'someone'} {fmtWhen(String(base.updated_at))}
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
          <Button onClick={() => onSave(name.trim())} disabled={busy || name.trim() === ''}>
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

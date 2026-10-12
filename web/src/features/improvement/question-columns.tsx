import { Badge, Button, FormGroup, Label, Textarea } from '@keboola/design'
import { useEffect, useState } from 'react'
import { RowActions, type Column, type RowAction } from '../../patterns'
import { DialogShell } from '../../patterns/DialogShell'
import { formatDay } from './format'
import type { OpenQuestion } from './types'

export type QuestionView = 'open' | 'answered' | 'dismissed'

export const QUESTION_VIEWS: readonly { id: QuestionView; label: string }[] = [
  { id: 'open', label: 'Open' },
  { id: 'answered', label: 'Answered' },
  { id: 'dismissed', label: 'Dismissed' },
]

export function matchesQuestion(row: OpenQuestion, term: string): boolean {
  const needle = term.trim().toLowerCase()
  return !needle || row.subject.toLowerCase().includes(needle)
}

export const QUESTION_COLUMNS: Column<OpenQuestion>[] = [
  {
    id: 'question',
    header: 'Question',
    cell: (row) => (
      <>
        {row.subject}{' '}
        {row.reopened && (
          <Badge variant="pill" color="orange-inverse" title="Asked again after it was decided">
            Reopened
          </Badge>
        )}
      </>
    ),
  },
  {
    id: 'people',
    header: 'People asking',
    headTitle: 'At least this many people asked it',
    cell: (row) => row.distinct_users,
  },
  { id: 'conversations', header: 'Conversations', cell: (row) => row.conversations },
  { id: 'last', header: 'Last asked', cell: (row) => formatDay(row.last_seen_at) },
]

export function questionActions(
  row: OpenQuestion,
  handlers: {
    answer: (row: OpenQuestion) => void
    dismiss: (row: OpenQuestion) => void
    reopen: (row: OpenQuestion) => void
  },
) {
  const actions: RowAction[] =
    row.status === 'open'
      ? [
          { label: 'Answer', tone: 'primary', onClick: () => handlers.answer(row) },
          { label: 'Dismiss', onClick: () => handlers.dismiss(row) },
        ]
      : [{ label: 'Reopen', onClick: () => handlers.reopen(row) }]
  return <RowActions actions={actions} />
}

export function AnswerDialog({
  question,
  busy,
  onCancel,
  onAnswer,
}: {
  question: OpenQuestion | null
  busy: boolean
  onCancel: () => void
  onAnswer: (answer: string) => void
}) {
  const [answer, setAnswer] = useState('')
  useEffect(() => {
    if (question) setAnswer('')
  }, [question])
  return (
    <DialogShell
      open={question !== null}
      title="Answer this question"
      body={question?.subject}
      initialFocusId="imp-answer"
      onDismiss={onCancel}
      actions={
        <>
          <Button variant="invisible" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          <Button onClick={() => onAnswer(answer)} disabled={busy || answer.trim() === ''}>
            {busy ? 'Sending…' : 'Send to review'}
          </Button>
        </>
      }
    >
      <FormGroup>
        <Label htmlFor="imp-answer">Answer</Label>
        <Textarea
          id="imp-answer"
          value={answer}
          onValueChange={setAnswer}
          maxLength={4000}
          disabled={busy}
        />
      </FormGroup>
    </DialogShell>
  )
}

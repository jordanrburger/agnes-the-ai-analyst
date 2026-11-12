import { Badge, Button, FormGroup, Label, Textarea } from '@keboola/design'
import { useEffect, useState } from 'react'
import {
  AppLink,
  RowActions,
  Timestamp,
  TitleCell,
  type Column,
  type RowAction,
} from '../../patterns'
import { newRequestPath } from '../decisions/requests'
import { decisionPath } from '../decisions/types'
import { DialogShell } from '../../patterns/DialogShell'
import { StatusMark } from '../../patterns/StatusMark'
import type { OpenQuestion } from './types'

export type QuestionView = 'open' | 'not_question' | 'answered' | 'dismissed' | 'decided'

export const QUESTION_VIEWS: readonly { id: QuestionView; label: string }[] = [
  { id: 'open', label: 'Open' },
  { id: 'answered', label: 'Answered' },
  { id: 'dismissed', label: 'Dismissed' },
  { id: 'decided', label: 'Decided' },
]

export const ROUTED_QUESTION_VIEWS: readonly { id: QuestionView; label: string }[] = [
  { id: 'open', label: 'Open' },
  { id: 'not_question', label: 'Not questions' },
  { id: 'answered', label: 'Answered' },
  { id: 'dismissed', label: 'Dismissed' },
  { id: 'decided', label: 'Decided' },
]

export function inQuestionView(row: OpenQuestion, view: QuestionView, routed: boolean): boolean {
  if (!routed) return row.status === view
  if (view === 'not_question') return row.status === 'open' && row.is_question === false
  if (view === 'open') return row.status === 'open' && row.is_question !== false
  return row.status === view
}

export function questionSearchText(row: OpenQuestion): string[] {
  return [...row.wordings.map((wording) => wording.subject), row.domain?.name ?? '']
}

const baseQuestionColumns = (openHref: (questionId: string) => string): Column<OpenQuestion>[] => [
  {
    id: 'question',
    header: 'Question',
    cell: (row) => (
      <>
        <TitleCell href={openHref(row.question_id)} title={row.subject} />
        {row.wordings.length > 1 && (
          <Badge variant="pill" color="gray-inverse">
            {row.wordings.length} wordings
          </Badge>
        )}{' '}
        {row.suggested_merges.length > 0 && (
          <Badge variant="pill" color="blue-inverse">
            {row.suggested_merges.length} similar
          </Badge>
        )}{' '}
        {row.reopened && (
          <span title="Asked again after it was decided">
            <StatusMark tone="needs-you" label="Reopened" />
          </span>
        )}
        {row.status === 'decided' && row.decision_id && (
          <>
            {' · '}
            <AppLink href={decisionPath(row.decision_id)}>
              Decided: {row.decision_title ?? 'a company decision'}
            </AppLink>
          </>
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
  {
    id: 'domain',
    header: 'Domain',
    headTitle: 'Whose decision rights the question falls under',
    compact: 'hide',
    cell: (row) =>
      row.domain ? (
        <>
          {row.domain.name}
          {row.domain_suggested && (
            <>
              {' '}
              <Badge
                variant="pill"
                color="gray-inverse"
                title="Suggested from the gaps in the same conversations or the domain's wording; set it to confirm"
              >
                Suggested
              </Badge>
            </>
          )}
        </>
      ) : (
        'None'
      ),
  },
  { id: 'last', header: 'Last asked', cell: (row) => <Timestamp value={row.last_seen_at} /> },
]

const TOPIC_COLUMN: Column<OpenQuestion> = {
  id: 'topic',
  header: 'Conversation Topic',
  headTitle: 'The Conversation Topic most of the conversations asking it sit in',
  compact: 'hide',
  cell: (row) => {
    const flagged = row.topics.find((topic) => topic.finding_id)
    const topic = flagged ?? row.topics[0]
    if (!topic) return '–'
    return (
      <>
        {topic.topic_name ?? 'Not named yet'}
        {flagged && (
          <>
            {' '}
            <Badge
              variant="pill"
              color="orange-inverse"
              title="People in this Topic keep running into knowledge nobody wrote down"
            >
              Topic Finding
            </Badge>
          </>
        )}
      </>
    )
  },
}

export function questionColumns(
  openHref: (questionId: string) => string,
  showTopic = false,
): Column<OpenQuestion>[] {
  const columns = baseQuestionColumns(openHref)
  if (!showTopic) return columns
  const [question, ...rest] = columns
  return question ? [question, TOPIC_COLUMN, ...rest] : [TOPIC_COLUMN]
}

export function questionActions(
  row: OpenQuestion,
  handlers: {
    answer: (row: OpenQuestion) => void
    dismiss: (row: OpenQuestion) => void
    reopen: (row: OpenQuestion) => void
  },
  decisionsOn = false,
) {
  if (row.status === 'decided') return null
  const actions: RowAction[] =
    row.status === 'open'
      ? [
          { label: 'Answer', tone: 'primary', onClick: () => handlers.answer(row) },
          ...(decisionsOn
            ? [{ label: 'Request a decision', href: newRequestPath(row.question_id) }]
            : []),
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
          <Button
            onClick={() => onAnswer(answer)}
            disabled={busy}
            disabledReason={answer.trim() === '' ? 'Write an answer first.' : undefined}
          >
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

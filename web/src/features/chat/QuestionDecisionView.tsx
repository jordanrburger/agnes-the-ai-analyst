import { useEffect, useRef, type ReactNode } from 'react'
import { mayTakeFocus } from './quickFocus'
import { AnswerSummary, QuestionBlock, type QuestionAnswers } from '@keboola/design'
import type { QuestionCard, QuestionDecision } from './model'
import { QuickClarifyCard } from './QuickClarifyCard'
import { forgetQuestionDraft } from './useQuestionDraft'
import {
  answersFrom,
  QUESTION_RECORD,
  questionSteps,
  questionTitle,
  shownLabel,
} from './questionAnswers'

type Variant = 'success' | 'dismissed' | 'expired'

const VARIANT: Readonly<Record<QuestionDecision, Variant>> = {
  answered: 'success',
  dismissed: 'dismissed',
  timeout: 'expired',
  cancelled: 'expired',
  unattended: 'expired',
}

const answeredLines = (card: QuestionCard) =>
  card.questions.flatMap((q) => {
    const answer = card.answers[q.question]
    return answer
      ? [{ question: q.question, answer: answer.split(', ').map(shownLabel).join(', ') }]
      : []
  })

export const QuestionDecisionView = ({
  card,
  brand,
  quick = false,
  onAnswer,
  onDismiss,
}: {
  card: QuestionCard
  brand: string
  quick?: boolean
  onAnswer: (answers: Record<string, string>) => void
  onDismiss: () => void
}) => {
  const settled = card.decision !== null
  useEffect(() => {
    if (settled) forgetQuestionDraft(card.requestId)
  }, [settled, card.requestId])
  const [first, ...rest] = questionSteps(card.questions)
  const title = questionTitle(brand, card.questions.length, card.decision !== null)
  const answered = card.decision === 'answered' ? answeredLines(card) : []
  if (answered.length > 0 && answered.length === card.questions.length) {
    return (
      <section aria-label={title} className="tailwindcss-preflight tw:flex tw:flex-col tw:gap-1">
        {answered.map(({ question, answer }) => (
          <p key={question} className="tw:m-0 tw:text-sm tw:text-muted-foreground">
            {question} <span aria-hidden>·</span>{' '}
            <span className="tw:font-medium tw:text-foreground">{answer}</span>
          </p>
        ))}
      </section>
    )
  }
  if (card.decision || !first) {
    return (
      <section aria-label={title} className="tailwindcss-preflight tw:flex tw:flex-col tw:gap-1">
        <p className="tw:m-0 tw:text-sm tw:font-medium">{title}</p>
        <AnswerSummary
          variant={VARIANT[card.decision ?? 'cancelled']}
          statusLabel={
            card.decision === 'answered' ? undefined : QUESTION_RECORD[card.decision ?? 'cancelled']
          }
          items={card.questions.map((q) => {
            const answer = card.answers[q.question]
            return {
              question: q.question,
              answer: answer ? answer.split(', ').map(shownLabel).join(', ') : undefined,
            }
          })}
        />
      </section>
    )
  }
  const submit = (answers: QuestionAnswers) => {
    if (card.sending) return
    const picked = answersFrom(card.questions, answers)
    if (Object.keys(picked).length === 0) onDismiss()
    else onAnswer(picked)
  }
  const dismiss = () => {
    if (!card.sending) onDismiss()
  }
  if (quick) {
    return (
      <section aria-label={`${title}: ${first.question}`} className="tailwindcss-preflight">
        <QuickClarifyCard
          title={title}
          steps={[first, ...rest]}
          sending={card.sending}
          draftId={card.requestId}
          onSubmit={submit}
        />
      </section>
    )
  }
  return (
    <FocusedQuestion label={`${title}: ${first.question}`}>
      <p className="tw:m-0 tw:text-sm tw:font-medium">{title}</p>
      <QuestionBlock steps={[first, ...rest]} showSkip onSubmit={submit} onClose={dismiss} />
    </FocusedQuestion>
  )
}

const FocusedQuestion = ({ label, children }: { label: string; children: ReactNode }) => {
  const ref = useRef<HTMLElement>(null)
  useEffect(() => {
    const target = ref.current?.querySelector<HTMLElement>(
      '[role="group"][tabindex], [role="button"][tabindex="0"]',
    )
    if (target && mayTakeFocus()) target.focus({ preventScroll: true })
  }, [])
  return (
    <section
      ref={ref}
      aria-label={label}
      className="tailwindcss-preflight tw:flex tw:flex-col tw:gap-1"
    >
      {children}
    </section>
  )
}

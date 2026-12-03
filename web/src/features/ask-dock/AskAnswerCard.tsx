import { Button } from '@keboola/design'
import { Fragment, useState, type ReactNode } from 'react'
import { AppLink, StateView } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import { useBrand } from '../../brand'
import { AnswerMarkdown } from '../chat/AnswerMarkdown'
import { ApprovalDecisionView } from '../chat/ApprovalDecisionView'
import type { BlockComponents } from '../chat/SealedBlock'
import type { AskAnswer, AskThread } from './useAskThread'

export interface AskAnswerCardProps {
  thread: AskThread
  brand: string
  earlier?: AskAnswer
  components?: BlockComponents
  extra?: (answer: AskAnswer) => ReactNode
}

export const chatHref = (chatId: string) => `/chat?session=${encodeURIComponent(chatId)}`

export function OpenInChat({ chatId, label = 'Open in chat' }: { chatId: string; label?: string }) {
  return <AppLink href={chatHref(chatId)}>{label}</AppLink>
}

export function AskAnswerCard({ thread, brand, earlier, components, extra }: AskAnswerCardProps) {
  const answer = earlier ?? thread.answer
  if (!answer) return null
  return (
    <section className="ask-answer" aria-label={`${brand}’s answer`}>
      {answer.quote && <blockquote className="ask-answer__quote">{answer.quote}</blockquote>}
      <p className="ask-answer__question">{answer.question}</p>
      <AskAnswerBody thread={thread} answer={answer} components={components} />
      {!earlier && answer.approval && (
        <ApprovalDecisionView
          card={answer.approval}
          brand={brand}
          onDecide={(choice) => thread.decide(choice)}
        />
      )}
      {!earlier && (
        <p className="tw:sr-only" role="status">
          {answer.status === 'done' ? `${brand} answered.` : ''}
        </p>
      )}
      {extra?.(answer)}
    </section>
  )
}

export function AskThreadView({
  after,
  fold = 0,
  ...props
}: Omit<AskAnswerCardProps, 'earlier'> & {
  after?: (answer: AskAnswer) => ReactNode
  fold?: number
}) {
  const [openedAt, setOpenedAt] = useState<number | null>(null)
  const hidden = fold > 0 && openedAt !== fold ? fold : 0
  const history = props.thread.history
  return (
    <div className="ask-thread">
      {fold > 0 && (
        <Button
          type="button"
          variant="invisible"
          size="small"
          aria-expanded={!hidden}
          onClick={() => setOpenedAt(hidden ? fold : null)}
        >
          {hidden
            ? `Show earlier conversation (${pluralize(hidden, 'message')})`
            : 'Hide earlier conversation'}
        </Button>
      )}
      {history.map((earlier, i) =>
        i < hidden ? null : (
          <Fragment key={earlier.turnId ?? `${i}:${earlier.question}`}>
            <AskAnswerCard {...props} earlier={earlier} />
            {after?.(earlier)}
          </Fragment>
        ),
      )}
      {history.length >= hidden && (
        <>
          <AskAnswerCard {...props} />
          {props.thread.answer && after?.(props.thread.answer)}
        </>
      )}
    </div>
  )
}

export function AskAnswerBody({
  thread,
  answer,
  components,
}: {
  thread: AskThread
  answer: AskAnswer
  components?: BlockComponents
}) {
  const brand = useBrand()
  if (answer.status === 'failed')
    return (
      <StateView
        state="failed"
        size="inline"
        message={answer.error ?? `${brand.full} couldn’t answer that.`}
        action={
          answer === thread.answer && answer.retryable !== false && thread.canRetry ? (
            <Button variant="secondary" size="small" onClick={thread.retry}>
              Try again
            </Button>
          ) : undefined
        }
      />
    )
  if (answer.text)
    return (
      <div className="ask-answer__text">
        <AnswerMarkdown
          text={answer.text}
          streaming={answer.status === 'writing'}
          components={components}
        />
      </div>
    )
  if (answer.status === 'done') return null
  return (
    <p className="ask-answer__note" role="status">
      {answer.note}…
    </p>
  )
}

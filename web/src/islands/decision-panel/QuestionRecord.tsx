import { Badge } from '@keboola/design'
import { Check, CircleHelp } from '@keboola/design/icons'
import { shownLabel } from './QuestionPanel'

export type RecordItem = { header?: string; question: string; answer?: string }

type Props = {
  title: string
  items: readonly RecordItem[]
  status?: string
}

export function QuestionRecord({ title, items, status }: Props) {
  return (
    <section className="question-record" aria-label={title}>
      <header className="question-panel__head">
        <CircleHelp className="question-panel__icon" aria-hidden />
        <span className="question-panel__title">{title}</span>
      </header>
      {items.map((item, i) => (
        <div key={i} className="question-record__item">
          {item.header && <span className="question-panel__kicker">{item.header}</span>}
          <span className="question-record__question">{item.question}</span>
          {item.answer && (
            <span className="question-record__answer">
              <Check className="question-record__tick" aria-hidden />
              {item.answer.split(', ').map(shownLabel).join(', ')}
            </span>
          )}
        </div>
      ))}
      {status && (
        <div className="question-record__status">
          <Badge variant="pill" color="gray-inverse">
            {status}
          </Badge>
        </div>
      )}
    </section>
  )
}

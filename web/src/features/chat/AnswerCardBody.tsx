import { AnswerMarkdown } from './AnswerMarkdown'
import { AnswerBasedOn } from './AnswerBasedOn'
import { AnswerCardTile } from './AnswerCardTile'
import { splitHeadline, type AnswerCardData } from './answerCard'

export const AnswerCardBody = ({
  card,
  text,
  chooser,
}: {
  card: AnswerCardData
  text: string
  chooser: string
}) => {
  const split = splitHeadline(text, card.headline)
  const body = split ? split.rest : text
  return (
    <div className="tw:flex tw:flex-col tw:gap-3" data-answer-text>
      {split && <AnswerMarkdown text={split.headline} streaming={false} />}
      <AnswerCardTile card={card} />
      {body && <AnswerMarkdown text={body} streaming={false} rawSvg />}
      <AnswerBasedOn card={card} chooser={chooser} />
    </div>
  )
}

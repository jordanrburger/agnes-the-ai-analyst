import { AnswerMarkdown } from './AnswerMarkdown'
import { AnswerBasedOn } from './AnswerBasedOn'
import { AnswerCardTile } from './AnswerCardTile'
import { splitHeadline, type AnswerCardData } from './answerCard'
import type { SourceClaim } from './model'

export const AnswerCardBody = ({
  card,
  text,
  claims,
  chooser,
}: {
  card: AnswerCardData
  text: string
  claims: readonly SourceClaim[]
  chooser: string
}) => {
  const split = splitHeadline(text)
  const body = split ? split.rest : text
  return (
    <div className="tw:flex tw:flex-col tw:gap-3" data-answer-text>
      {split && <AnswerMarkdown text={split.headline} streaming={false} />}
      <AnswerCardTile card={card} />
      {body && <AnswerMarkdown text={body} streaming={false} rawSvg />}
      <AnswerBasedOn card={card} claims={claims} chooser={chooser} />
    </div>
  )
}

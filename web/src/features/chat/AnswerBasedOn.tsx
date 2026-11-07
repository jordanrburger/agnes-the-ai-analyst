import { TagChip } from '../../patterns'
import { dateTime } from '../../patterns/moment'
import { basedOnTags, type AnswerCardData } from './answerCard'
import type { SourceClaim } from './model'

export const AnswerBasedOn = ({
  card,
  claims,
  chooser,
}: {
  card: AnswerCardData
  claims: readonly SourceClaim[]
  chooser: string
}) => {
  const tags = basedOnTags(card, claims, chooser)
  const asOf = card.data_as_of ? dateTime(card.data_as_of) : ''
  const facts = [
    ...tags.filter((tag) => !tag.chosen).map((tag) => tag.text),
    ...(asOf ? [`Data as of ${asOf}`] : []),
  ]
  const chosen = tags.filter((tag) => tag.chosen)
  return (
    <section aria-label="Based on" className="tw:flex tw:flex-col tw:gap-1.5">
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">
        {`Based on: ${facts.join(' · ')}`}
      </p>
      {chosen.length > 0 && (
        <div className="tw:flex tw:flex-wrap tw:gap-1.5">
          {chosen.map((tag) => (
            <TagChip key={tag.text} active>
              {tag.text}
            </TagChip>
          ))}
        </div>
      )}
    </section>
  )
}

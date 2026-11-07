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
  const asOf = card.data_as_of ? dateTime(card.data_as_of) : ''
  return (
    <section aria-label="Based on" className="tw:flex tw:flex-col tw:gap-2">
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">Based on</p>
      <div className="tw:flex tw:flex-wrap tw:gap-1.5">
        {basedOnTags(card, claims, chooser).map((tag) => (
          <TagChip key={tag.text} active={tag.chosen}>
            {tag.text}
          </TagChip>
        ))}
        {asOf && <TagChip>{`Data as of ${asOf}`}</TagChip>}
      </div>
    </section>
  )
}

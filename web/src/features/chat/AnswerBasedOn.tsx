import { TagChip } from '../../patterns'
import { basedOnTags, type AnswerCardData } from './answerCard'
import { asOf, JUDGMENT_TITLE } from './sources'

export const AnswerBasedOn = ({ card, chooser }: { card: AnswerCardData; chooser: string }) => {
  const tags = basedOnTags(card, chooser)
  const facts = [
    ...tags.filter((tag) => !tag.chosen).map((tag) => tag.text),
    ...(card.data_as_of ? [`Data as of ${asOf(card.data_as_of)}`] : []),
  ]
  const chosen = tags.filter((tag) => tag.chosen)
  return (
    <section aria-label="Based on" className="tw:flex tw:flex-col tw:gap-1.5">
      <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">{`Based on: ${facts.join(' · ')}`}</p>
      {chosen.length > 0 && (
        <div className="tw:flex tw:flex-wrap tw:gap-1.5">
          {chosen.map((tag) => (
            <TagChip key={tag.text} title={JUDGMENT_TITLE}>
              {tag.text}
            </TagChip>
          ))}
        </div>
      )}
    </section>
  )
}

import { MetricCard, MetricCardGrid } from '../../patterns'
import { changesOf, deltaOf, type AnswerCardData } from './answerCard'

export const AnswerCardTile = ({ card }: { card: AnswerCardData }) => {
  const [first, ...more] = changesOf(card)
  return (
    <MetricCardGrid label={card.label} columns={2}>
      <MetricCard
        label={`${card.label} · ${card.period}`}
        value={card.value}
        delta={deltaOf(first)}
        foot={more.length > 0 ? more.join(' · ') : undefined}
      />
    </MetricCardGrid>
  )
}

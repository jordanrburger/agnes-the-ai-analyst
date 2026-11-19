import { Button } from '@keboola/design'
import { Pin } from '@keboola/design/icons'
import { formatNumber } from '../../patterns/numberFormat'
import { PIN_COPY } from './pinHome'
import { usePinAnswer, type AnswerPin } from './usePinAnswer'

export const KeyNumberCard = ({
  value,
  title,
  source,
  pin,
}: {
  value: number
  title: string
  source: string
  pin: AnswerPin | undefined
}) => {
  const { pinned, pinning, pinNow } = usePinAnswer()
  return (
    <section className="chat-key-number" aria-label={`${title}: ${formatNumber(value)}`}>
      <span className="chat-key-number__value">{formatNumber(value)}</span>
      <span className="chat-key-number__text">
        <span className="chat-key-number__title">{title}</span>
        <span className="chat-key-number__source">{source}</span>
      </span>
      {pin && (
        <Button
          variant="invisible"
          size="small"
          className="chat-key-number__pin"
          disabled={pinning}
          disabledReason={pinned ? 'Already pinned to Home' : undefined}
          onClick={() => pinNow(pin)}
        >
          <Pin aria-hidden size={13} />
          {pinned ? PIN_COPY.pinned : PIN_COPY.label}
        </Button>
      )}
    </section>
  )
}

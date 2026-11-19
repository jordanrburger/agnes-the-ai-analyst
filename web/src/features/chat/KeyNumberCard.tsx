import { Button, Tooltip } from '@keboola/design'
import { ChartColumn, Copy, Pin } from '@keboola/design/icons'
import { ChatCaption, ChatKeyNumber } from '../../patterns/ChatBlocks'
import { formatNumber } from '../../patterns/numberFormat'
import { copyText } from '../../patterns/useCopy'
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
  const shown = formatNumber(value, { digits: Math.abs(value) < 1 ? 6 : 2 })
  const pinLabel = pinned ? PIN_COPY.pinned : PIN_COPY.label
  return (
    <ChatKeyNumber
      label={`${title}: ${shown}`}
      value={shown}
      caption={
        <ChatCaption
          icon={<ChartColumn />}
          title={title}
          meta={source}
          actions={
            <>
              {pin &&
                (pinned ? (
                  <Button
                    variant="invisible"
                    size="icon-xs"
                    aria-label={pinLabel}
                    disabledReason="Already pinned to Home"
                  >
                    <Pin aria-hidden />
                  </Button>
                ) : (
                  <Tooltip tooltip={pinLabel} placement="top" triggerAsChild>
                    <Button
                      variant="invisible"
                      size="icon-xs"
                      aria-label={pinLabel}
                      disabledReason={pinning ? 'Pinning to Home…' : undefined}
                      onClick={() => pinNow(pin)}
                    >
                      <Pin aria-hidden />
                    </Button>
                  </Tooltip>
                ))}
              <Tooltip tooltip="Copy number" placement="top" triggerAsChild>
                <Button
                  variant="invisible"
                  size="icon-xs"
                  aria-label="Copy number"
                  onClick={() => void copyText(String(value), { copied: 'Number copied' })}
                >
                  <Copy aria-hidden />
                </Button>
              </Tooltip>
            </>
          }
        />
      }
    />
  )
}

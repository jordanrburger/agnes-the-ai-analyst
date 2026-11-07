import { Button, Card, Kbd } from '@keboola/design'
import { useRef, type KeyboardEvent } from 'react'
import { KeyHints, type KeyHint } from '../../patterns'
import { cardArmed } from './quickFocus'
import { quickKey } from './quickKeys'
import { useQuickCardFocus } from './useQuickCardFocus'

export const CANT_HELP_MAX_ACTIONS = 2

const PAUSED_REASON = 'This conversation is read-only or paused.'

const hints = (count: number): KeyHint[] => [
  { keys: [count > 1 ? `1–${count}` : '1'], label: 'choose' },
]

export const CantHelpCard = ({
  reason,
  actions,
  disabled,
  onPick,
}: {
  reason: string
  actions: readonly string[]
  disabled: boolean
  onPick: (text: string) => void
}) => {
  const ref = useRef<HTMLDivElement | null>(null)
  useQuickCardFocus(ref)
  const shown = actions.slice(0, CANT_HELP_MAX_ACTIONS)

  const onKeyDown = (event: KeyboardEvent<HTMLDivElement>) => {
    const key = quickKey(event.nativeEvent)
    if (key?.kind !== 'digit') return
    const action = shown[key.digit - 1]
    if (action === undefined) return
    event.preventDefault()
    event.stopPropagation()
    if (!disabled && cardArmed(event.currentTarget)) onPick(action)
  }

  return (
    <div ref={ref} data-quick-card="" aria-keyshortcuts="1 2" onKeyDown={onKeyDown}>
      <div
        data-quick-focus=""
        tabIndex={-1}
        role="group"
        aria-label={`Can't help: ${reason}`}
        className="tw:rounded-xl tw:outline-none tw:focus-visible:ring-2 tw:focus-visible:ring-ring"
      >
        <Card bordered padding="medium">
          <div className="tw:flex tw:flex-col tw:gap-3">
            <p className="tw:m-0 tw:text-sm tw:font-medium">Can't help with this</p>
            <p className="tw:m-0 tw:text-base">{reason}</p>
            <div className="tw:flex tw:flex-col tw:gap-2">
              {shown.map((action, index) => (
                <Button
                  key={action}
                  variant={index === 0 ? 'primary' : 'secondary'}
                  size="small"
                  disabledReason={disabled ? PAUSED_REASON : undefined}
                  aria-keyshortcuts={String(index + 1)}
                  onClick={() => onPick(action)}
                >
                  <span className="tw:inline-flex tw:items-center tw:gap-2">
                    <Kbd aria-hidden>{index + 1}</Kbd>
                    {action}
                  </span>
                </Button>
              ))}
            </div>
            <KeyHints align="start" hints={hints(shown.length)} />
          </div>
        </Card>
      </div>
    </div>
  )
}

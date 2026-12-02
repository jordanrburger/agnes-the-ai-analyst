import { Button, Card, Kbd } from '@keboola/design'
import { useRef, type KeyboardEvent } from 'react'
import { ChatInlineNotice, KeyHints, useLookNext, type KeyHint } from '../../patterns'
import { cardArmed } from './quickFocus'
import { quickKey } from './quickKeys'
import { useQuickCardFocus } from './useQuickCardFocus'

export const CANT_HELP_MAX_ACTIONS = 2

const PAUSED_REASON = 'This conversation is read-only or paused.'

const SUGGESTED = 'You could:'

const hints = (count: number): KeyHint[] =>
  count === 0
    ? []
    : [
        {
          keys: [count === 1 ? '1' : `1–${count}`],
          label: 'pick a suggestion, or just keep typing',
        },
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
  const next = useLookNext()
  const shown = actions.slice(0, CANT_HELP_MAX_ACTIONS)
  const noticeAction = (index: number) => {
    const action = shown[index]
    return action === undefined
      ? undefined
      : {
          label: action,
          keyshortcuts: String(index + 1),
          disabledReason: disabled ? PAUSED_REASON : undefined,
          onClick: () => onPick(action),
        }
  }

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
    <div
      ref={ref}
      data-quick-card=""
      onKeyDown={onKeyDown}
      className="tw:flex tw:flex-col tw:gap-1"
    >
      <div
        data-quick-focus=""
        tabIndex={-1}
        role="group"
        aria-label={`Can't help: ${reason}`}
        aria-keyshortcuts={shown.map((_, index) => String(index + 1)).join(' ')}
        className="tw:rounded-xl tw:p-0.5 tw:outline-none tw:focus-visible:ring-2 tw:focus-visible:ring-inset tw:focus-visible:ring-ring"
      >
        {next ? (
          <ChatInlineNotice
            tone="info"
            action={noticeAction(0)}
            secondaryAction={noticeAction(1)}
            actionFirst
            actionsLabel={SUGGESTED}
          >
            {reason}
          </ChatInlineNotice>
        ) : (
          <Card bordered padding="medium">
            <div className="tw:flex tw:flex-col tw:gap-3">
              <p className="tw:m-0 tw:text-sm tw:font-medium">Can't help with this</p>
              <p className="tw:m-0 tw:text-base">{reason}</p>
              <div className="tw:flex tw:flex-col tw:gap-2">
                <p className="tw:m-0 tw:text-sm tw:text-muted-foreground">{SUGGESTED}</p>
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
            </div>
          </Card>
        )}
      </div>
      <KeyHints align="start" hints={hints(shown.length)} />
    </div>
  )
}

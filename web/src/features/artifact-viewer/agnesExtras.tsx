import { Button, Tooltip, TooltipProvider } from '@keboola/design'
import { ChevronDown, ChevronUp, MessageSquare } from '@keboola/design/icons'
import { IconButton } from '../../patterns/IconButton'
import { pluralize } from '../../patterns/pluralize'
import type { AskAnswer } from '../ask-dock/useAskThread'

const REFUSED =
  /\b(?:(?:can[’']?t|cannot|can not|unable to|not able to)\b[^.!?\n]{0,40}\b(?:change|edit|update|modify|rewrite)|only editors can change)/i

export const cantChange = (answer: AskAnswer) =>
  answer.status === 'done' && REFUSED.test(answer.text)

const CHANGE_ASK =
  /^\s*(?:change|replace)\s+["'\u201c\u2018](.+?)["'\u201d\u2019]\s+(?:to|with)\s+["'\u201c\u2018](.+?)["'\u201d\u2019]\s*\.?\s*$/i

export function commentFromQuestion(question: string): string {
  const asked = CHANGE_ASK.exec(question)
  return asked
    ? `Could this say \u201c${asked[2]}\u201d instead of \u201c${asked[1]}\u201d?`
    : question
}

export function LeaveComment({ onClick }: { onClick: () => void }) {
  return (
    <div className="ask-answer__edits">
      <Button type="button" variant="secondary" size="small" onClick={onClick}>
        <MessageSquare aria-hidden size={14} />
        Leave a comment
      </Button>
    </div>
  )
}

const SHOW_TO_STEP = 'Show changes to step through them.'

export function ChangePill({
  shown,
  count,
  formatting = 0,
  readers,
  liveData,
  onToggle,
  onStep,
  onReaders,
}: {
  shown: boolean
  count: number | null
  formatting?: number
  readers: number
  liveData: boolean
  onToggle: () => void
  onStep: (dir: 1 | -1) => void
  onReaders?: () => void
}) {
  const hint = `Readers see v${readers}.${liveData ? ' Live data charts don’t show here.' : ''}`
  return (
    <div className="change-pill" role="group" aria-label="Unpublished changes">
      {count !== null && (
        <span role="status">
          {[
            count === 0 && !formatting
              ? 'No text changes'
              : count
                ? pluralize(count, 'change')
                : null,
            formatting ? pluralize(formatting, 'formatting change') : null,
          ]
            .filter(Boolean)
            .join(' · ')}
        </span>
      )}
      {!!count && (
        <>
          <IconButton
            label="Previous change"
            variant="invisible"
            size="icon-sm"
            disabled={!shown}
            disabledReason={shown ? undefined : SHOW_TO_STEP}
            onClick={() => onStep(-1)}
          >
            <ChevronUp aria-hidden size={16} />
          </IconButton>
          <IconButton
            label="Next change"
            variant="invisible"
            size="icon-sm"
            disabled={!shown}
            disabledReason={shown ? undefined : SHOW_TO_STEP}
            onClick={() => onStep(1)}
          >
            <ChevronDown aria-hidden size={16} />
          </IconButton>
        </>
      )}
      <TooltipProvider>
        <Tooltip tooltip={hint} placement="top" triggerAsChild>
          <Button
            type="button"
            variant="invisible"
            size="small"
            aria-label={`${shown ? 'Hide changes' : 'Show changes'}. ${hint}`}
            onClick={onToggle}
          >
            {shown ? 'Hide changes' : 'Show changes'}
          </Button>
        </Tooltip>
      </TooltipProvider>
      {onReaders && (
        <Button type="button" variant="invisible" size="small" onClick={onReaders}>
          Readers’ version
        </Button>
      )}
    </div>
  )
}

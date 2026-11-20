import { Button, Tooltip, TooltipProvider } from '@keboola/design'
import { ChevronDown, ChevronUp, MessageSquare } from '@keboola/design/icons'
import { IconButton } from '../../patterns/IconButton'
import { pluralize } from '../../patterns/pluralize'
import type { AskAnswer } from '../ask-dock/useAskThread'

const REFUSED =
  /\b(can[’']?t|cannot|can not|unable to|not able to)\b[^.!?\n]{0,40}\b(change|edit|update|modify|rewrite)/i

export const cantChange = (answer: AskAnswer) =>
  answer.status === 'done' && REFUSED.test(answer.text)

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

export function ChangePill({
  shown,
  count,
  formatting = 0,
  readers,
  liveData,
  onToggle,
  onStep,
}: {
  shown: boolean
  count: number | null
  formatting?: number
  readers: number
  liveData: boolean
  onToggle: () => void
  onStep: (dir: 1 | -1) => void
}) {
  const hint = `Readers see v${readers}.${liveData ? ' Live data charts don’t show here.' : ''}`
  return (
    <div className="change-pill" role="group" aria-label="Unpublished changes">
      {shown && count !== null && (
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
      {shown && !!count && (
        <>
          <IconButton
            label="Previous change"
            variant="invisible"
            size="icon-sm"
            onClick={() => onStep(-1)}
          >
            <ChevronUp aria-hidden size={16} />
          </IconButton>
          <IconButton
            label="Next change"
            variant="invisible"
            size="icon-sm"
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
    </div>
  )
}

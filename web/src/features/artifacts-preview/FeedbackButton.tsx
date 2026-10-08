import { Button, Popover, Textarea } from '@keboola/design'
import { useEffect, useState } from 'react'
import { MAX_COMMENT } from './api'
import { PopoverAnchor } from './PopoverAnchor'
import { TYPE } from './styles'
import type { PreviewFeedback } from './types'

interface FeedbackProps {
  initial?: PreviewFeedback | null
  onSend: (body: { vote: -1 | 1; comment?: string | null }) => Promise<unknown>
  open?: boolean
  onOpenChange?: (open: boolean) => void
  anchorOnly?: boolean
}

export function FeedbackButton({
  initial,
  onSend,
  open: controlledOpen,
  onOpenChange,
  anchorOnly = false,
}: FeedbackProps) {
  const [ownOpen, setOwnOpen] = useState(false)
  const open = controlledOpen ?? ownOpen
  const setOpen = onOpenChange ?? setOwnOpen
  const [vote, setVote] = useState<-1 | 1 | null>(null)
  const [comment, setComment] = useState('')
  const [state, setState] = useState<'idle' | 'sending' | 'sent' | 'failed'>('idle')

  useEffect(() => {
    setVote(initial?.vote === 1 || initial?.vote === -1 ? initial.vote : null)
    setComment(initial?.comment ?? '')
  }, [initial])

  const send = async () => {
    if (vote === null) return
    setState('sending')
    try {
      await onSend({ vote, comment: comment.trim() || null })
      setState('sent')
    } catch {
      setState('failed')
    }
  }

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <Popover.Trigger asChild>
        {anchorOnly ? (
          <PopoverAnchor />
        ) : (
          <Button type="button" variant="outline" size="small">
            Feedback
          </Button>
        )}
      </Popover.Trigger>
      <Popover.Content align="end" className="tw:w-80">
        <div className="tw:flex tw:flex-col tw:gap-3">
          <p className="tw:font-semibold">How is the new Artifacts page?</p>
          <div className="tw:flex tw:gap-2" role="group" aria-label="Your vote">
            <Button
              type="button"
              size="small"
              variant={vote === 1 ? 'primary' : 'outline'}
              aria-pressed={vote === 1}
              aria-label="Thumbs up"
              onClick={() => setVote(1)}
            >
              <span aria-hidden="true">👍</span> Good
            </Button>
            <Button
              type="button"
              size="small"
              variant={vote === -1 ? 'primary' : 'outline'}
              aria-pressed={vote === -1}
              aria-label="Thumbs down"
              onClick={() => setVote(-1)}
            >
              <span aria-hidden="true">👎</span> Not good
            </Button>
          </div>
          <Textarea
            aria-label="Comment"
            placeholder="Anything we should know? (optional)"
            maxLength={MAX_COMMENT}
            value={comment}
            onValueChange={setComment}
          />
          <div className="tw:flex tw:items-center tw:justify-between">
            <span role="status" style={TYPE.body}>
              {state === 'sent' && 'Thanks, saved.'}
              {state === 'failed' && 'Could not send. Try again.'}
            </span>
            <Button
              type="button"
              size="small"
              disabled={vote === null || state === 'sending'}
              onClick={send}
            >
              Send
            </Button>
          </div>
        </div>
      </Popover.Content>
    </Popover>
  )
}

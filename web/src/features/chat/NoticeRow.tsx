import { Button, ChatNotice } from '@keboola/design'
import { ChatInlineNotice } from '../../patterns'
import type { ChatNotice as Notice } from './model'

export const NoticeRow = ({
  notice,
  onContinue,
  onRetry,
  inline = false,
}: {
  notice: Notice
  onContinue: (() => void) | null
  onRetry: (() => void) | null
  inline?: boolean
}) => {
  const action = notice.action
    ? { label: notice.action.label, run: notice.action.run }
    : notice.resumable && onContinue
      ? { label: 'Continue', run: onContinue }
      : notice.retry && onRetry
        ? { label: 'Retry', run: onRetry }
        : null
  if (inline)
    return (
      <ChatInlineNotice
        tone={notice.tone}
        details={notice.details}
        action={action ? { label: action.label, onClick: action.run } : undefined}
      >
        {notice.text}
      </ChatInlineNotice>
    )
  return (
    <ChatNotice
      tone={notice.tone}
      details={notice.details}
      action={
        action ? (
          <Button variant="secondary" size="small" onClick={action.run}>
            {action.label}
          </Button>
        ) : undefined
      }
    >
      {notice.text}
    </ChatNotice>
  )
}

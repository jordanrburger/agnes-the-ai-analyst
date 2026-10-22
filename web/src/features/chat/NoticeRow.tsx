import { Button, ChatNotice } from '@keboola/design'
import type { ChatNotice as Notice } from './model'

export const NoticeRow = ({
  notice,
  onContinue,
}: {
  notice: Notice
  onContinue: (() => void) | null
}) => {
  const action = notice.action
    ? { label: notice.action.label, run: notice.action.run }
    : notice.resumable && onContinue
      ? { label: 'Continue', run: onContinue }
      : null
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

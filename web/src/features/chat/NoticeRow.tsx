import { Button, ChatNotice } from '@keboola/design'
import type { ChatNotice as Notice } from './model'

export const NoticeRow = ({
  notice,
  onContinue,
}: {
  notice: Notice
  onContinue: (() => void) | null
}) => (
  <ChatNotice
    tone={notice.tone}
    details={notice.details}
    action={
      notice.resumable && onContinue ? (
        <Button variant="secondary" size="small" onClick={onContinue}>
          Continue
        </Button>
      ) : undefined
    }
  >
    {notice.text}
  </ChatNotice>
)

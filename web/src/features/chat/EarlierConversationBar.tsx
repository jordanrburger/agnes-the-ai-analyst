import { Button, ChatNotice } from '@keboola/design'

export const EarlierConversationBar = ({ onBack }: { onBack: (() => void) | null }) => (
  <ChatNotice
    tone="info"
    action={
      onBack ? (
        <Button variant="secondary" size="small" onClick={onBack}>
          Back to current
        </Button>
      ) : undefined
    }
  >
    Earlier conversation · read only
  </ChatNotice>
)

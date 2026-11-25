import { Button } from '@keboola/design'

export function ShowConversationButton({ onClick }: { onClick: () => void }) {
  return (
    <Button
      variant="secondary"
      size="small"
      onClick={onClick}
      className="tw:absolute tw:bottom-2 tw:left-1/2 tw:z-10 tw:-translate-x-1/2 tw:rounded-full tw:shadow-md"
    >
      Show conversation
    </Button>
  )
}

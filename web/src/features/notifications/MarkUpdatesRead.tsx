import { Button } from '@keboola/design'

export function MarkUpdatesRead({ busy, onClick }: { busy: boolean; onClick: () => void }) {
  return (
    <Button
      size="small"
      variant="outline"
      aria-disabled={busy || undefined}
      onClick={busy ? undefined : onClick}
    >
      Mark updates as read
    </Button>
  )
}

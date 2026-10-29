import { Button } from '@keboola/design'
import { AppLink } from '../../patterns'

export function ActivateReason({
  checking,
  failed,
  reason,
  href,
  onRecheck,
}: {
  checking: boolean
  failed: boolean
  reason: string | undefined
  href: string
  onRecheck: () => void
}) {
  if (checking) return <span className="tw:text-sm">Checking…</span>
  if (!failed && reason === undefined) return null
  return (
    <span className="tw:inline-flex tw:flex-wrap tw:items-center tw:gap-2 tw:text-sm">
      {failed ? <span>{reason}</span> : <AppLink href={href}>{reason}</AppLink>}
      <Button type="button" variant="invisible" size="small" onClick={onRecheck}>
        Check again
      </Button>
    </span>
  )
}

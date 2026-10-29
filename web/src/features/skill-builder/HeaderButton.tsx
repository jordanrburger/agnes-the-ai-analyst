import { Button } from '@keboola/design'

export function HeaderButton({
  label,
  busy,
  reason,
  primary,
  onClick,
}: {
  label: string
  busy: string | null
  reason: string
  primary?: boolean
  onClick: () => void
}) {
  return (
    <Button
      variant={primary ? 'primary' : 'secondary'}
      disabled={busy !== null || reason !== ''}
      title={reason || undefined}
      aria-label={reason ? `${label} — ${reason}` : undefined}
      aria-busy={busy !== null || undefined}
      onClick={onClick}
    >
      {busy ?? label}
    </Button>
  )
}

import { Button } from '@keboola/design'

export function HeaderAction({
  label,
  busyLabel,
  busy,
  onClick,
}: {
  label: string
  busyLabel: string
  busy: boolean
  onClick: () => void
}) {
  return (
    <Button variant="secondary" disabled={busy} onClick={onClick}>
      {busy ? busyLabel : label}
    </Button>
  )
}

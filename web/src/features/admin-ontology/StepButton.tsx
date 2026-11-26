import { Button } from '@keboola/design'

export function StepButton({
  kind,
  label,
  onClick,
}: {
  kind: 'primary' | 'secondary'
  label: string
  onClick: () => void
}) {
  return (
    <Button type="button" variant={kind} onClick={onClick}>
      {label}
    </Button>
  )
}

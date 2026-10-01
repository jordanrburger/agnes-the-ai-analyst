import { Textarea } from '@keboola/design'

export function OverrideReason({
  value,
  onChange,
}: {
  value: string
  onChange: (value: string) => void
}) {
  return (
    <Textarea
      value={value}
      onValueChange={onChange}
      minRows={3}
      placeholder="Reason for overriding the blocked verdict (required)"
    />
  )
}

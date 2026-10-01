import { Textarea } from '@keboola/design'

export const OVERRIDE_REASON_MIN = 4
export const OVERRIDE_REASON_MAX = 2000

export function isValidOverrideReason(value: string): boolean {
  const length = value.trim().length
  return length >= OVERRIDE_REASON_MIN && length <= OVERRIDE_REASON_MAX
}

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
      maxLength={OVERRIDE_REASON_MAX}
      placeholder="Reason for overriding the blocked verdict (required)"
    />
  )
}

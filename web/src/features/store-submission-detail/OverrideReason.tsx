import { FormGroup, Textarea } from '@keboola/design'

export const OVERRIDE_REASON_MIN = 4
export const OVERRIDE_REASON_MAX = 2000

function reasonLength(value: string): number {
  return [...value.trim()].length
}

export function isValidOverrideReason(value: string): boolean {
  const length = reasonLength(value)
  return length >= OVERRIDE_REASON_MIN && length <= OVERRIDE_REASON_MAX
}

export function OverrideReason({
  value,
  onChange,
}: {
  value: string
  onChange: (value: string) => void
}) {
  const tooLong = reasonLength(value) > OVERRIDE_REASON_MAX
  return (
    <>
      <Textarea
        value={value}
        onValueChange={onChange}
        minRows={3}
        state={tooLong ? 'error' : 'default'}
        aria-invalid={tooLong}
        placeholder="Reason for overriding the blocked verdict (required)"
      />
      {tooLong && (
        <FormGroup.Error>
          {`The reason is ${reasonLength(value)} characters; the limit is ${OVERRIDE_REASON_MAX}.`}
        </FormGroup.Error>
      )}
    </>
  )
}

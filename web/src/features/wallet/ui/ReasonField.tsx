import { Textarea } from '@keboola/design'
import { useId } from 'react'

export const REASON_MAX = 500

export function reasonIsValid(reason: string): boolean {
  const length = reason.trim().length
  return length > 0 && length <= REASON_MAX
}

export function reasonTooLong(reason: string): boolean {
  return reason.trim().length > REASON_MAX
}

export interface ReasonFieldProps {
  value: string
  required: boolean
  onChange: (value: string) => void
}

export function ReasonField({ value, required, onChange }: ReasonFieldProps) {
  const id = useId()
  const tooLong = reasonTooLong(value)
  return (
    <div className="tw:flex tw:flex-col tw:gap-1">
      <label htmlFor={id}>{required ? 'Reason (required)' : 'Reason (optional)'}</label>
      <Textarea
        id={id}
        value={value}
        onValueChange={onChange}
        minRows={2}
        state={tooLong ? 'error' : 'default'}
        aria-invalid={tooLong}
        aria-required={required}
      />
      {tooLong && <span role="alert">{`The reason is longer than ${REASON_MAX} characters.`}</span>}
    </div>
  )
}

export function StopsAndContinues({ stops, continues }: { stops: string; continues: string[] }) {
  return (
    <>
      <section aria-label="What stops" className="tw:flex tw:flex-col tw:gap-1">
        <strong>What stops</strong>
        <span>{stops}</span>
      </section>
      <section aria-label="What keeps running" className="tw:flex tw:flex-col tw:gap-1">
        <strong>What keeps running</strong>
        <ul className="tw:m-0 tw:pl-5">
          {continues.map((line) => (
            <li key={line}>{line}</li>
          ))}
        </ul>
      </section>
    </>
  )
}

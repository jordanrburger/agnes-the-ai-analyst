import { Button, Label, PasswordInput, TextInput } from '@keboola/design'
import { useRef, useState } from 'react'

export interface CopyValueProps {
  id: string
  label: string
  value: string
  secret?: boolean
  failedLabel?: string
}

type CopyState = { kind: 'idle' } | { kind: 'copied' | 'failed'; value: string }

export function CopyValue({
  id,
  label,
  value,
  secret = false,
  failedLabel = 'Copy failed, select the value and copy it',
}: CopyValueProps) {
  const [copy, setCopy] = useState<CopyState>({ kind: 'idle' })
  const attempt = useRef(0)
  const copyValue = () => {
    const run = ++attempt.current
    const settle = (kind: 'copied' | 'failed') => {
      if (run === attempt.current) setCopy({ kind, value })
    }
    if (!navigator.clipboard) {
      settle('failed')
      return
    }
    navigator.clipboard.writeText(value).then(
      () => settle('copied'),
      () => settle('failed'),
    )
  }
  const shown = copy.kind !== 'idle' && copy.value === value ? copy.kind : 'idle'
  const buttonLabel = shown === 'copied' ? 'Copied' : shown === 'failed' ? failedLabel : 'Copy'
  return (
    <div className="tw:flex tw:flex-col tw:gap-1.5">
      <Label htmlFor={id}>{label}</Label>
      <div className="tw:flex tw:items-center tw:gap-2">
        {secret ? (
          <PasswordInput id={id} value={value} readOnly passwordToggleLabel={label} />
        ) : (
          <TextInput id={id} value={value} readOnly />
        )}
        <Button type="button" variant="outline" onClick={copyValue}>
          {buttonLabel}
        </Button>
      </div>
    </div>
  )
}

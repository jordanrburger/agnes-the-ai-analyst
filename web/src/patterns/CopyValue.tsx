import { Button, Label, PasswordInput, TextInput } from '@keboola/design'
import { useState } from 'react'

export interface CopyValueProps {
  id: string
  label: string
  value: string
  secret?: boolean
  failedLabel?: string
}

type CopyState = 'idle' | 'copied' | 'failed'

export function CopyValue({
  id,
  label,
  value,
  secret = false,
  failedLabel = 'Copy failed, select the value and copy it',
}: CopyValueProps) {
  const [copy, setCopy] = useState<CopyState>('idle')
  const copyValue = () => {
    if (!navigator.clipboard) {
      setCopy('failed')
      return
    }
    navigator.clipboard.writeText(value).then(
      () => setCopy('copied'),
      () => setCopy('failed'),
    )
  }
  const buttonLabel = copy === 'copied' ? 'Copied' : copy === 'failed' ? failedLabel : 'Copy'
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

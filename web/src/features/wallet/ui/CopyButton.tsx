import { Button } from '@keboola/design'
import { useState } from 'react'
import { copyText } from './copy'

export interface CopyButtonProps {
  value: string
  label: string
  text?: string
}

export function CopyButton({ value, label, text = 'Copy ID' }: CopyButtonProps) {
  const [state, setState] = useState<'idle' | 'copied' | 'failed'>('idle')
  const onClick = () => {
    copyText(value).then(
      () => setState('copied'),
      () => setState('failed'),
    )
  }
  return (
    <Button
      type="button"
      size="small"
      variant="outline"
      aria-label={label}
      title={value}
      onClick={onClick}
    >
      {state === 'copied' ? 'Copied' : state === 'failed' ? 'Copy failed' : text}
    </Button>
  )
}

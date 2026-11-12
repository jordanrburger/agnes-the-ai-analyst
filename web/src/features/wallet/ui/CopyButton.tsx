import { Button } from '@keboola/design'
import { Copy, CopyCheck } from '@keboola/design/icons'
import { useState } from 'react'
import { copyText } from '../../../patterns/useCopy'

export interface CopyButtonProps {
  value: string
  label: string
  text?: string
}

type CopyState = 'idle' | 'copied' | 'failed'

function useCopy(value: string) {
  const [state, setState] = useState<CopyState>('idle')
  const copy = () => {
    void copyText(value, { copied: null, failed: null }).then((copied) =>
      setState(copied ? 'copied' : 'failed'),
    )
  }
  return { state, copy }
}

export function CopyButton({ value, label, text = 'Copy ID' }: CopyButtonProps) {
  const { state, copy } = useCopy(value)
  return (
    <Button
      type="button"
      size="small"
      variant="secondary"
      aria-label={label}
      title={value}
      onClick={copy}
    >
      {state === 'copied' ? 'Copied' : state === 'failed' ? 'Copy failed' : text}
    </Button>
  )
}

export function CopyIdButton({ value }: { value: string }) {
  const { state, copy } = useCopy(value)
  const title = state === 'copied' ? 'Copied' : state === 'failed' ? 'Copy failed' : 'Copy ID'
  return (
    <>
      <Button
        type="button"
        variant="invisible"
        size="icon-xs"
        aria-label="Copy ID"
        title={title}
        className="tw:shrink-0"
        onClick={copy}
      >
        {state === 'copied' ? <CopyCheck aria-hidden size={14} /> : <Copy aria-hidden size={14} />}
      </Button>
      <span role="status" className="tw:sr-only">
        {state === 'idle' ? '' : title}
      </span>
    </>
  )
}

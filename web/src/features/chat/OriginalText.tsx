import { ButtonInline } from '@keboola/design'
import { useState } from 'react'
import { CodeBlock } from '../../patterns'

export const OriginalText = ({ text }: { text: string }) => {
  const [open, setOpen] = useState(false)
  return (
    <div className="tw:flex tw:flex-col tw:items-start tw:gap-1">
      <ButtonInline color="link" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        Show original text
      </ButtonInline>
      {open && <CodeBlock label="Original text" code={text} wrap />}
    </div>
  )
}

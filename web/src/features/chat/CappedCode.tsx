import { ButtonInline } from '@keboola/design'
import { useState } from 'react'
import { CodeBlock } from '../../patterns'
import { ARGS_PREVIEW_CHARS } from './toolText'
import { formatNumber } from '../../patterns/numberFormat'

export const CappedCode = ({ label, code }: { label: string; code: string }) => {
  const [full, setFull] = useState(false)
  if (code.length <= ARGS_PREVIEW_CHARS) return <CodeBlock label={label} code={code} />
  return (
    <div className="tw:flex tw:flex-col tw:items-start tw:gap-1">
      <CodeBlock label={label} code={full ? code : `${code.slice(0, ARGS_PREVIEW_CHARS)}\n…`} />
      <ButtonInline color="link" aria-expanded={full} onClick={() => setFull((open) => !open)}>
        {full ? 'Show less' : `Show all (${formatNumber(code.length)} chars)`}
      </ButtonInline>
    </div>
  )
}

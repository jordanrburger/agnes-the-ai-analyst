import { ButtonInline } from '@keboola/design'
import { Markdown } from '../../patterns/markdown'
import { useState } from 'react'
import { TEXT_PREVIEW_CHARS } from './toolText'
import { TOOL_MARKDOWN_COMPONENTS } from './toolMarkdown'

export const TextResult = ({ text }: { text: string }) => {
  const [full, setFull] = useState(false)
  const long = text.length > TEXT_PREVIEW_CHARS
  return (
    <div className="tw:flex tw:flex-col tw:items-start tw:gap-1">
      <Markdown rhythm="chrome" sortable highlight components={TOOL_MARKDOWN_COMPONENTS}>
        {long && !full ? `${text.slice(0, TEXT_PREVIEW_CHARS)}…` : text}
      </Markdown>
      {long && (
        <ButtonInline color="link" aria-expanded={full} onClick={() => setFull((o) => !o)}>
          {full ? 'Show less' : 'Show full result'}
        </ButtonInline>
      )}
    </div>
  )
}

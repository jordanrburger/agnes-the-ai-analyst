import { Markdown, splitSealedBlocks, withholdOpenTail } from '@keboola/design'
import { DIAGRAM_LANGUAGES } from '../../patterns/diagramLanguages'
import { useMemo } from 'react'
import { SealedBlock } from './SealedBlock'
import { stripTrailerFences } from './trailerFences'

const HELD_FENCES = [...DIAGRAM_LANGUAGES, 'svg', 'sources', 'next_actions', 'run_report']

export const AnswerMarkdown = ({ text, streaming }: { text: string; streaming: boolean }) => {
  const { sealed, tail } = useMemo(() => splitSealedBlocks(stripTrailerFences(text)), [text])
  const shownTail = streaming
    ? withholdOpenTail(tail, { diagram: HELD_FENCES, tableHead: true })
    : tail
  return (
    <Markdown.Root headingScale="compact">
      {sealed.map((block, index) => (
        <SealedBlock
          key={index}
          source={block}
          caret={streaming && !shownTail && index === sealed.length - 1 ? 'writing' : undefined}
        />
      ))}
      {shownTail && (
        <Markdown.Block
          highlight
          sortable
          allowSvgFences
          diagramDownload
          caret={streaming ? 'writing' : undefined}
        >
          {shownTail}
        </Markdown.Block>
      )}
    </Markdown.Root>
  )
}

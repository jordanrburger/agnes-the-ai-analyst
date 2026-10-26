import { DIAGRAM_LANGUAGES, Markdown, splitSealedBlocks, withholdOpenTail } from '@keboola/design'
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
    <Markdown.Root>
      {sealed.map((block, index) => (
        <SealedBlock key={index} source={block} />
      ))}
      {shownTail && (
        <Markdown.Block highlight sortable allowSvgFences diagramDownload>
          {shownTail}
        </Markdown.Block>
      )}
    </Markdown.Root>
  )
}

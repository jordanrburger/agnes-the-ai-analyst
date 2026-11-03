import { splitSealedBlocks, withholdOpenTail } from '@keboola/design'
import { Markdown } from '../../patterns/markdown'
import { useLookNext } from '../../patterns'
import { DIAGRAM_LANGUAGES } from '../../patterns/diagramLanguages'
import { useMemo } from 'react'
import { SealedBlock } from './SealedBlock'
import { useStreamSealing } from './streamSealing'
import { stripTrailerFences } from './trailerFences'

const HELD_FENCES = [...DIAGRAM_LANGUAGES, 'svg', 'sources', 'next_actions', 'run_report']

export const AnswerMarkdown = ({ text, streaming }: { text: string; streaming: boolean }) => {
  const next = useLookNext()
  const caretMoment = next && streaming ? 'writing' : undefined
  const sealing = useStreamSealing()
  const { sealed, tail } = useMemo(() => {
    const answer = stripTrailerFences(text)
    return sealing ? splitSealedBlocks(answer) : { sealed: [], tail: answer }
  }, [text, sealing])
  const shownTail = streaming
    ? withholdOpenTail(tail, { diagram: HELD_FENCES, tableHead: true })
    : tail
  return (
    <Markdown.Root headingScale={next ? 'compact' : undefined}>
      {sealed.map((block, index) => (
        <SealedBlock
          key={index}
          source={block}
          caret={!shownTail && index === sealed.length - 1 ? caretMoment : undefined}
        />
      ))}
      {shownTail && (
        <Markdown.Block highlight sortable allowSvgFences diagramDownload caret={caretMoment}>
          {shownTail}
        </Markdown.Block>
      )}
    </Markdown.Root>
  )
}

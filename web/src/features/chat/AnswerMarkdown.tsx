import { splitSealedBlocks, withholdOpenTail } from '@keboola/design'
import { Markdown } from '../../patterns/markdown'
import { useLookNext } from '../../patterns'
import { DIAGRAM_LANGUAGES } from '../../patterns/diagramLanguages'
import { useMemo } from 'react'
import { SealedBlock } from './SealedBlock'
import { useStreamSealing } from './streamSealing'
import { stripTrailerFences } from './trailerFences'
import { fenceRawSvg } from './rawSvgFence'

const HELD_FENCES = [...DIAGRAM_LANGUAGES, 'svg', 'sources', 'next_actions', 'run_report']

export const AnswerMarkdown = ({
  text,
  streaming,
  rawSvg = false,
}: {
  text: string
  streaming: boolean
  rawSvg?: boolean
}) => {
  const next = useLookNext()
  const caretMoment = next && streaming ? 'writing' : undefined
  const sealing = useStreamSealing()
  const { sealed, tail } = useMemo(() => {
    const stripped = stripTrailerFences(text)
    const answer = rawSvg ? fenceRawSvg(stripped) : stripped
    return sealing ? splitSealedBlocks(answer) : { sealed: [], tail: answer }
  }, [text, sealing, rawSvg])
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

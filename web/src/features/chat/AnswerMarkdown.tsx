import { splitSealedBlocks, withholdOpenTail } from '@keboola/design'
import { Markdown } from '../../patterns/markdown'
import { useLookNext } from '../../patterns'
import { DIAGRAM_LANGUAGES } from '../../patterns/diagramLanguages'
import { diagramViewerHost, diagramViewerAction } from '../../patterns/ProseBlocks'
import { useMemo } from 'react'
import { SealedBlock, type BlockComponents } from './SealedBlock'
import { useStreamSealing } from './streamSealing'
import { stripTrailerFences } from './trailerFences'
import { fenceRawSvg } from './rawSvgFence'
import { repairIconTokens } from './iconTokens'
import { diagramFullScreenOn } from '../../patterns/diagramFullScreen'

const HELD_FENCES = [...DIAGRAM_LANGUAGES, 'svg', 'sources', 'next_actions', 'run_report']

export const AnswerMarkdown = ({
  text,
  streaming,
  rawSvg = false,
  components,
}: {
  text: string
  streaming: boolean
  rawSvg?: boolean
  components?: BlockComponents
}) => {
  const next = useLookNext()
  const caretMoment = next && streaming ? 'writing' : undefined
  const sealing = useStreamSealing()
  const fullScreen = diagramFullScreenOn()
  const diagramActions = fullScreen ? diagramViewerAction : undefined
  const { sealed, tail } = useMemo(() => {
    const stripped = repairIconTokens(stripTrailerFences(text))
    const answer = rawSvg ? fenceRawSvg(stripped) : stripped
    return sealing ? splitSealedBlocks(answer) : { sealed: [], tail: answer }
  }, [text, sealing, rawSvg])
  const shownTail = streaming
    ? withholdOpenTail(tail, { diagram: HELD_FENCES, tableHead: true })
    : tail
  return (
    <Markdown.Root
      headingScale={next ? 'compact' : undefined}
      className={fullScreen ? diagramViewerHost : undefined}
    >
      {sealed.map((block, index) => (
        <SealedBlock
          key={index}
          source={block}
          caret={!shownTail && index === sealed.length - 1 ? caretMoment : undefined}
          components={components}
          diagramActions={diagramActions}
        />
      ))}
      {shownTail && (
        <Markdown.Block
          highlight
          sortable
          allowSvgFences
          diagramDownload
          diagramActions={diagramActions}
          caret={caretMoment}
          components={components}
        >
          {shownTail}
        </Markdown.Block>
      )}
    </Markdown.Root>
  )
}

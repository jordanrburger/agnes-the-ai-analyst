import { splitSealedBlocks, withholdOpenTail } from '@keboola/design'
import { Markdown } from '../../patterns/markdown'
import { useLookNext } from '../../patterns'
import { DIAGRAM_LANGUAGES } from '../../patterns/diagramLanguages'
import { diagramViewerHost, diagramViewerAction } from '../../patterns/ProseBlocks'
import { useMemo } from 'react'
import { AnswerChart } from './AnswerChart'
import { AnswerGridTable } from './AnswerGridTable'
import { answerPieces, fencedChartOf } from './chartSpec'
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
  const blocks = useMemo<BlockComponents>(
    () => (next ? { table: AnswerGridTable, ...components } : components),
    [components, next],
  )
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
  const tailPieces = useMemo(
    () =>
      !shownTail
        ? []
        : next
          ? answerPieces(shownTail)
          : [{ kind: 'text' as const, text: shownTail }],
    [shownTail, next],
  )
  return (
    <Markdown.Root
      headingScale={next ? 'compact' : undefined}
      className={fullScreen ? diagramViewerHost : undefined}
    >
      {sealed.map((block, index) => {
        const chart = next ? fencedChartOf(block) : null
        return chart ? (
          <AnswerChart key={index} spec={chart} />
        ) : (
          <SealedBlock
            key={index}
            source={block}
            caret={!shownTail && index === sealed.length - 1 ? caretMoment : undefined}
            components={blocks}
            diagramActions={diagramActions}
          />
        )
      })}
      {tailPieces.map((piece, index) =>
        piece.kind === 'chart' ? (
          <AnswerChart key={`tail-${index}`} spec={piece.spec} />
        ) : (
          <Markdown.Block
            key={`tail-${index}`}
            highlight
            sortable
            allowSvgFences
            diagramDownload
            diagramActions={diagramActions}
            caret={index === tailPieces.length - 1 ? caretMoment : undefined}
            components={blocks}
          >
            {piece.text}
          </Markdown.Block>
        ),
      )}
    </Markdown.Root>
  )
}

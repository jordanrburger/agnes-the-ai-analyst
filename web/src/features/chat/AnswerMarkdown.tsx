import { splitSealedBlocks, withholdOpenTail } from '@keboola/design'
import { Markdown } from '../../patterns/markdown'
import { useLookNext } from '../../patterns'
import { DIAGRAM_LANGUAGES } from '../../patterns/diagramLanguages'
import { useMemo } from 'react'
import { AnswerChart } from './AnswerChart'
import { AnswerGridTable } from './AnswerGridTable'
import { answerPieces, fencedChartOf } from './chartSpec'
import { SealedBlock, type BlockComponents } from './SealedBlock'
import { useStreamSealing } from './streamSealing'
import { stripTrailerFences } from './trailerFences'
import { fenceRawSvg } from './rawSvgFence'

const HELD_FENCES = [
  ...DIAGRAM_LANGUAGES,
  'svg',
  'sources',
  'next_actions',
  'run_report',
  'builder_patch',
]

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
  const { sealed, tail } = useMemo(() => {
    const stripped = stripTrailerFences(text)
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
    <Markdown.Root headingScale={next ? 'compact' : undefined}>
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

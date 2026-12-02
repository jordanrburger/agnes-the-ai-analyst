import { splitSealedBlocks, withholdOpenTail } from '@keboola/design'
import { Lexer } from 'marked'
import { Markdown } from '../../patterns/markdown'
import { useLookNext } from '../../patterns'
import { DIAGRAM_LANGUAGES } from '../../patterns/diagramLanguages'
import { diagramViewerHost, diagramViewerAction } from '../../patterns/ProseBlocks'
import { useMemo, type ReactNode } from 'react'
import { AnswerChart } from './AnswerChart'
import { AnswerGridTable } from './AnswerGridTable'
import { answerPieces, fencedChartOf, type AnswerPiece } from './chartSpec'
import { SealedBlock, type BlockComponents } from './SealedBlock'
import { useStreamSealing } from './streamSealing'
import { stripTrailerFences } from './trailerFences'
import { fenceRawSvg } from './rawSvgFence'
import { repairIconTokens } from './iconTokens'
import { diagramFullScreenOn } from '../../patterns/diagramFullScreen'
import { ChatViewBlock, ChatViewPending } from './genui/ChatViewBlock'
import { fencedViewOf, hasOpenView, splitViews, viewKeyOf, type ViewSplit } from './genui/fence'
import { VIEW_LANGUAGE } from './genui/schema'
import {
  inBubbles,
  isBubbleProse,
  isWidgetToken,
  useInBubble,
  type BubbleEntry,
} from './TextBubble'

const HELD_FENCES = [
  ...DIAGRAM_LANGUAGES,
  'svg',
  'sources',
  'next_actions',
  'run_report',
  'builder_patch',
  VIEW_LANGUAGE,
]

interface TailBlock {
  source: string
  prose: boolean
  code: boolean
}

const tailBlocks = (text: string): TailBlock[] => {
  const tokens = new Lexer().lex(text)
  const blocks: TailBlock[] = []
  const definitions: string[] = []
  for (const token of tokens) {
    const last = blocks.at(-1)
    if (token.type === 'def') definitions.push(token.raw.trim())
    else if (token.type === 'space' && last) last.source += token.raw
    else
      blocks.push({
        source: token.raw,
        prose: !isWidgetToken(token),
        code: token.type === 'code' || token.type === 'html',
      })
  }
  if (blocks.length < 2) return [{ source: text, prose: isBubbleProse(text), code: false }]
  if (definitions.length === 0) return blocks
  const links = definitions.join('\n')
  return blocks.map((block) =>
    block.code ? block : { ...block, source: `${block.source.trimEnd()}\n\n${links}\n` },
  )
}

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
  const pendingView = streaming && hasOpenView(tail)
  const tailPieces = useMemo<(AnswerPiece | ViewSplit)[]>(
    () =>
      !shownTail
        ? []
        : splitViews(shownTail).flatMap((piece): (AnswerPiece | ViewSplit)[] =>
            piece.kind === 'view'
              ? [piece]
              : next
                ? answerPieces(piece.text)
                : [{ kind: 'text' as const, text: piece.text }],
          ),
    [shownTail, next],
  )
  const seen = new Map<string, number>()
  const viewKey = (source: string) => {
    const hash = viewKeyOf(source)
    const n = (seen.get(hash) ?? 0) + 1
    seen.set(hash, n)
    return `view-${hash}-${n}`
  }
  const inBubble = useInBubble()
  const items: BubbleEntry[] = []
  const push = (node: ReactNode, prose: boolean) => items.push({ node, prose })
  sealed.forEach((block, index) => {
    const caret = !shownTail && index === sealed.length - 1 ? caretMoment : undefined
    const view = fencedViewOf(block)
    if (view !== null) {
      push(<ChatViewBlock key={viewKey(view)} source={view} />, false)
      return
    }
    const parts = splitViews(block)
    if (parts.some((part) => part.kind === 'view')) {
      parts.forEach((part, at) =>
        push(
          part.kind === 'view' ? (
            <ChatViewBlock key={viewKey(part.source)} source={part.source} />
          ) : (
            <SealedBlock
              key={`sealed-${index}-${at}`}
              source={part.text}
              caret={at === parts.length - 1 ? caret : undefined}
              components={blocks}
              diagramActions={diagramActions}
            />
          ),
          inBubble && part.kind !== 'view' && isBubbleProse(part.text),
        ),
      )
      return
    }
    const chart = next ? fencedChartOf(block) : null
    push(
      chart ? (
        <AnswerChart key={`sealed-${index}`} spec={chart} />
      ) : (
        <SealedBlock
          key={`sealed-${index}`}
          source={block}
          caret={caret}
          components={blocks}
          diagramActions={diagramActions}
        />
      ),
      inBubble && !chart && isBubbleProse(block),
    )
  })
  tailPieces.forEach((piece, index) => {
    if (piece.kind === 'view') {
      push(<ChatViewBlock key={viewKey(piece.source)} source={piece.source} />, false)
      return
    }
    if (piece.kind === 'chart') {
      push(<AnswerChart key={`tail-${index}`} spec={piece.spec} />, false)
      return
    }
    const parts = inBubble
      ? tailBlocks(piece.text)
      : [{ source: piece.text, prose: false, code: false }]
    parts.forEach((part, at) =>
      push(
        <Markdown.Block
          key={`tail-${index}-${at}`}
          highlight
          sortable
          allowSvgFences
          diagramDownload
          diagramActions={diagramActions}
          caret={
            index === tailPieces.length - 1 && at === parts.length - 1 ? caretMoment : undefined
          }
          components={blocks}
        >
          {part.source}
        </Markdown.Block>,
        part.prose,
      ),
    )
  })
  return (
    <Markdown.Root
      headingScale={next ? 'compact' : undefined}
      className={fullScreen ? diagramViewerHost : undefined}
    >
      {inBubble ? inBubbles(items) : items.map((item) => item.node)}
      {pendingView && <ChatViewPending />}
    </Markdown.Root>
  )
}

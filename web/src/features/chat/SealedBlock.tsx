import { type StreamingCaretMoment } from '@keboola/design'
import { Markdown } from '../../patterns/markdown'
import { memo, type ComponentProps } from 'react'

type BlockProps = ComponentProps<typeof Markdown.Block>

export type BlockComponents = BlockProps['components']

export const SealedBlock = memo(
  ({
    source,
    caret,
    components,
    diagramActions,
  }: {
    source: string
    caret?: StreamingCaretMoment
    components?: BlockComponents
    diagramActions?: BlockProps['diagramActions']
  }) => (
    <Markdown.Block
      highlight
      sortable
      allowSvgFences
      diagramDownload
      diagramActions={diagramActions}
      caret={caret}
      components={components}
    >
      {source}
    </Markdown.Block>
  ),
)
SealedBlock.displayName = 'SealedBlock'

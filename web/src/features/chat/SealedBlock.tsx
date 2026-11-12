import { type StreamingCaretMoment } from '@keboola/design'
import { Markdown } from '../../patterns/markdown'
import { memo, type ComponentProps } from 'react'

export type BlockComponents = ComponentProps<typeof Markdown.Block>['components']

export const SealedBlock = memo(
  ({
    source,
    caret,
    components,
  }: {
    source: string
    caret?: StreamingCaretMoment
    components?: BlockComponents
  }) => (
    <Markdown.Block
      highlight
      sortable
      allowSvgFences
      diagramDownload
      caret={caret}
      components={components}
    >
      {source}
    </Markdown.Block>
  ),
)
SealedBlock.displayName = 'SealedBlock'

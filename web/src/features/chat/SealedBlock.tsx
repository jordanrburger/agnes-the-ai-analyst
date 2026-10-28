import { Markdown, type StreamingCaretMoment } from '@keboola/design'
import { memo } from 'react'

export const SealedBlock = memo(
  ({ source, caret }: { source: string; caret?: StreamingCaretMoment }) => (
    <Markdown.Block highlight sortable allowSvgFences diagramDownload caret={caret}>
      {source}
    </Markdown.Block>
  ),
)
SealedBlock.displayName = 'SealedBlock'

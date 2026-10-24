import { Markdown } from '@keboola/design'
import { memo } from 'react'

export const SealedBlock = memo(({ source }: { source: string }) => (
  <Markdown.Block highlight sortable allowSvgFences diagramDownload>
    {source}
  </Markdown.Block>
))
SealedBlock.displayName = 'SealedBlock'

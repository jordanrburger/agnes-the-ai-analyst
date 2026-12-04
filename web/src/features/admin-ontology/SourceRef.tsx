import { ResourceChip } from '../../patterns'
import type { Draft } from './api'
import type { Example } from './model'

export function SourceRef({ draft, example }: { draft: Draft; example: Example }) {
  return (
    <span className="tw:flex tw:min-w-0">
      <ResourceChip
        kind="collection"
        glyph="doc"
        size="sm"
        name={example.document}
        href={draft.example_links?.[example.fileId]}
      />
    </span>
  )
}

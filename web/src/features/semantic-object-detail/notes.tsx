import type { ReactNode } from 'react'
import { Note } from '../../patterns'
import { modelHref } from './links'
import type { SemanticObjectDetail } from './types'

export function objectNotes(detail: SemanticObjectDetail, modelId?: string): ReactNode {
  if (detail.is_imported) {
    return (
      <Note
        tone="neutral"
        action={{
          label: 'See the model',
          href: modelHref(detail.slug, detail.back_tab, modelId),
          variant: 'secondary',
        }}
      >
        Imported from {detail.source_label} — read-only.
      </Note>
    )
  }
  return <Note tone="neutral">Created in Agnes.</Note>
}

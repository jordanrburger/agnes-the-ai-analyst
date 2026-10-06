import { Badge, Link } from '@keboola/design'
import type { ReactNode } from 'react'
import { modelHref } from './links'
import type { SemanticObjectDetail } from './types'

function provenance(detail: SemanticObjectDetail, modelId?: string): ReactNode {
  if (detail.is_imported) {
    return (
      <>
        <Badge variant="pill" color="gray-inverse">
          Imported from {detail.source_label} — read-only
        </Badge>
        <span aria-hidden="true">·</span>
        <Link href={modelHref(detail.slug, detail.back_tab, modelId)}>See the model</Link>
      </>
    )
  }
  return (
    <Badge variant="pill" color="gray-inverse">
      Created in Agnes
    </Badge>
  )
}

export function objectSubtitle(detail: SemanticObjectDetail, modelId?: string): ReactNode {
  return (
    <>
      {detail.description && <span className="tw:block">{detail.description}</span>}
      <span className="tw:mt-2 tw:flex tw:flex-wrap tw:items-center tw:gap-2">
        {provenance(detail, modelId)}
      </span>
    </>
  )
}

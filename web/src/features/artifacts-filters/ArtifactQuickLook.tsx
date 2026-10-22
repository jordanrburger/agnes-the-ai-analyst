import { Button } from '@keboola/design'
import type { ApiClient } from '../../api/client'
import { AppLink, ArtifactFrame, QuickLook } from '../../patterns'
import { formatTimestamp } from '../../patterns/timeFormat'
import { embedSrc } from '../artifact-reading/ArtifactReading'
import { ownerName } from './columns'
import type { ArtifactRowData } from './types'

export function ArtifactQuickLook({
  row,
  api,
  me,
  pageHref,
  position,
  onPrev,
  onNext,
  onClose,
}: {
  row: ArtifactRowData
  api: ApiClient
  me: string | null
  pageHref: string
  position: { index: number; total: number }
  onPrev?: () => void
  onNext?: () => void
  onClose: () => void
}) {
  const title = row.title || 'Untitled artifact'
  const version = row.head_version ?? null
  const when = row.updated_at ? formatTimestamp(row.updated_at, { mode: 'relative' }) : ''
  const meta = [ownerName(row, me), when && `updated ${when}`, version && `v${version}`]
    .filter(Boolean)
    .join(' · ')
  return (
    <QuickLook
      open
      title={title}
      meta={meta}
      position={position}
      onPrev={onPrev}
      onNext={onNext}
      onClose={onClose}
      actions={
        <>
          <Button variant="secondary" asChild>
            <AppLink href={pageHref}>Open page</AppLink>
          </Button>
          {row.url && (
            <Button asChild>
              <AppLink href={row.url} target="_blank" rel="noopener noreferrer">
                Open ↗
              </AppLink>
            </Button>
          )}
        </>
      }
    >
      {version !== null && (
        <ArtifactFrame
          title={title}
          seed={row.id}
          openHref={row.url}
          loadKey={`${row.id}@${version}`}
          load={() => embedSrc(api, { id: row.id, url: row.url }, version)}
        />
      )}
    </QuickLook>
  )
}

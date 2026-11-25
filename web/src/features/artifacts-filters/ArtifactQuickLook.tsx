import { Button } from '@keboola/design'
import type { ApiClient } from '../../api/client'
import { AppLink, ArtifactFrame, QuickLook } from '../../patterns'
import { formatTimestamp } from '../../patterns/timeFormat'
import { accessRequestHref, embedSrc } from '../artifact-viewer/embed'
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
  const edited = row.effective_updated_at ?? row.updated_at
  const when = edited ? formatTimestamp(edited, { mode: 'relative' }) : ''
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
              <AppLink href={row.url} external>
                Open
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
          accessHref={accessRequestHref(row.url)}
          loadKey={`${row.id}@${version}`}
          load={() => embedSrc(api, { id: row.id, url: row.url }, version)}
        />
      )}
    </QuickLook>
  )
}

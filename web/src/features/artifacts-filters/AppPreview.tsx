import { ArtifactCover } from '../../patterns'
import { PREVIEW_RATIO, isScreenshot } from './ArtifactPreview'
import type { ArtifactRowData } from './types'

export function AppPreview({ row }: { row: ArtifactRowData }) {
  const app = row.app
  if (!app) return null
  if (!app.cover_url)
    return <ArtifactCover title={row.title || app.slug} kind="app" seed={row.id} />
  return (
    <div
      aria-hidden
      className="tw:relative tw:overflow-hidden"
      style={{ aspectRatio: PREVIEW_RATIO }}
    >
      <img
        src={app.cover_url}
        alt=""
        loading="lazy"
        style={{
          position: 'absolute',
          inset: 0,
          width: '100%',
          height: '100%',
          objectFit: 'cover',
          objectPosition: isScreenshot(row) ? 'top center' : 'left top',
        }}
      />
    </div>
  )
}

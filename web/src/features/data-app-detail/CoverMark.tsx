import { Button } from '@keboola/design'
import { Pencil } from '@keboola/design/icons'
import { AppThumb } from '../data-apps-index/appArt'
import type { DataAppDetail } from './types'

export function CoverMark({
  app,
  canEdit,
  onEdit,
  comingSoon = false,
}: {
  app: DataAppDetail
  canEdit: boolean
  onEdit: () => void
  comingSoon?: boolean
}) {
  return (
    <span style={{ position: 'relative', display: 'inline-block', flexShrink: 0 }}>
      <AppThumb
        name={app.name}
        slug={app.slug}
        description={app.effective_description}
        coverUrl={app.cover_url}
        size={44}
      />
      {canEdit && (
        <Button
          type="button"
          variant="secondary"
          size="icon"
          aria-label="Change cover image"
          title={comingSoon ? 'Cover images: coming soon' : 'Change cover image'}
          disabled={comingSoon}
          onClick={onEdit}
          style={{
            position: 'absolute',
            right: -8,
            bottom: -8,
            width: 22,
            height: 22,
            minWidth: 22,
            padding: 0,
            borderRadius: '50%',
          }}
        >
          <Pencil aria-hidden size={11} />
        </Button>
      )}
    </span>
  )
}

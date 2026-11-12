import { IconButton } from '../../patterns/IconButton'
import { Pencil } from '@keboola/design/icons'
import { KindTile } from '../../patterns'
import { useLookNext } from '../../patterns/look'
import { AppThumb } from '../data-apps-index/appArt'
import type { DataAppDetail } from './types'

export function CoverMark({
  app,
  canEdit,
  onEdit,
}: {
  app: DataAppDetail
  canEdit: boolean
  onEdit: () => void
}) {
  const lookNext = useLookNext()
  return (
    <span style={{ position: 'relative', display: 'inline-block', flexShrink: 0 }}>
      {app.cover_url || !lookNext ? (
        <AppThumb
          name={app.name}
          slug={app.slug}
          description={app.effective_description}
          coverUrl={app.cover_url}
          size={44}
        />
      ) : (
        <KindTile kind="app" size={44} />
      )}
      {canEdit && (
        <IconButton
          variant="secondary"
          size="icon"
          label="Change the cover image"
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
        </IconButton>
      )}
    </span>
  )
}

import { IconButton } from '../../patterns/IconButton'
import { Pencil } from '@keboola/design/icons'
import { KindTile } from '../../patterns'
import { useLookNext } from '../../patterns/look'
import { AppThumb, authorCoverUrl } from '../data-apps-index/appArt'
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
  const cover = authorCoverUrl(app)
  return (
    <span className="tw:relative tw:inline-block tw:shrink-0">
      {cover || !lookNext ? (
        <AppThumb
          name={app.name}
          slug={app.slug}
          description={app.effective_description}
          coverUrl={cover}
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

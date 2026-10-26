import { ButtonInline } from '@keboola/design'
import { IconButton } from '../../patterns/IconButton'
import { Pencil } from '@keboola/design/icons'
import { ProseInline } from '../../patterns/ProseView'
import type { DataAppDetail } from './types'

export function DescriptionLine({
  app,
  canEdit,
  onEdit,
}: {
  app: DataAppDetail
  canEdit: boolean
  onEdit: () => void
}) {
  if (!canEdit) {
    return app.effective_description ? <ProseInline source={app.effective_description} /> : null
  }
  return (
    <div style={{ display: 'flex', alignItems: 'flex-start', gap: 6, width: '100%' }}>
      {app.effective_description ? (
        <div style={{ flex: '1 1 0', minWidth: 0 }}>
          <ProseInline source={app.effective_description} />
        </div>
      ) : (
        <ButtonInline type="button" onClick={onEdit}>
          Add a description so people and agents can find this app
        </ButtonInline>
      )}
      {app.effective_description && (
        <IconButton variant="invisible" size="icon" label="Edit description" onClick={onEdit}>
          <Pencil aria-hidden size={14} />
        </IconButton>
      )}
    </div>
  )
}

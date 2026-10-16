import { ButtonInline } from '@keboola/design'
import { IconButton } from '../../patterns/IconButton'
import { Pencil } from '@keboola/design/icons'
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
  if (!canEdit) return <>{app.effective_description || undefined}</>
  return (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
      {app.effective_description || (
        <ButtonInline type="button" onClick={onEdit}>
          Add a description so people and agents can find this app
        </ButtonInline>
      )}
      {app.effective_description && (
        <IconButton variant="invisible" size="icon" label="Edit description" onClick={onEdit}>
          <Pencil aria-hidden size={14} />
        </IconButton>
      )}
    </span>
  )
}

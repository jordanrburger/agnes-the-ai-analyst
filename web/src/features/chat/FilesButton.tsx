import { Badge, Button } from '@keboola/design'
import { FILES_BUTTON_ID } from './SessionFilesPanel'

export const FilesButton = ({
  count,
  open,
  onClick,
}: {
  count: number
  open: boolean
  onClick: () => void
}) => (
  <Button
    id={FILES_BUTTON_ID}
    variant="secondary"
    aria-expanded={open}
    aria-label={count > 0 ? `Session files, ${count}` : 'Session files'}
    title="View and download files generated in this conversation"
    onClick={onClick}
  >
    Files
    {count > 0 && <Badge color="gray-inverse">{count}</Badge>}
  </Button>
)

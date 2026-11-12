import { Toggle } from '@keboola/design'
import { NotebookIcon } from '@keboola/design/icons'
import { MEMORY_OFF_TITLE, MEMORY_ON_TITLE } from './memory'

export const MemoryToggle = ({
  off,
  disabled,
  onToggle,
}: {
  off: boolean
  disabled: boolean
  onToggle: () => void
}) => (
  <Toggle
    variant="ghost"
    size="small"
    pressed={off}
    disabled={disabled}
    onPressedChange={onToggle}
    aria-label="Chat without memory"
    title={off ? MEMORY_OFF_TITLE : MEMORY_ON_TITLE}
    icon={<NotebookIcon />}
  />
)

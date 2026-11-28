import { Command } from '@keboola/design'
import { Check } from '@keboola/design/icons'

export const PickerRow = ({
  value,
  label,
  hint,
  current,
  onPick,
}: {
  value: string
  label: string
  hint?: string
  current: boolean
  onPick: () => void
}) => (
  <Command.Item value={value} onSelect={onPick}>
    <span className="tw:flex tw:min-w-0 tw:flex-1 tw:flex-col">
      <span className="tw:truncate" title={label}>
        {label}
      </span>
      {hint && (
        <span className="tw:truncate tw:text-xs tw:text-muted-foreground" title={hint}>
          {hint}
        </span>
      )}
    </span>
    {current && <Check aria-hidden size={16} />}
  </Command.Item>
)

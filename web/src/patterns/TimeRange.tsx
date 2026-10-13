import { ToggleGroup } from '@keboola/design'

export interface TimeRangeOption<T extends string> {
  value: T
  label: string
  title?: string
}

export interface TimeRangeProps<T extends string> {
  value: T
  options: readonly TimeRangeOption<T>[]
  onChange: (value: T) => void
  label?: string
  disabled?: boolean
}

export function TimeRange<T extends string>({
  value,
  options,
  onChange,
  label = 'Time range',
  disabled,
}: TimeRangeProps<T>) {
  return (
    <ToggleGroup
      type="single"
      size="small"
      aria-label={label}
      value={value}
      disabled={disabled}
      onValueChange={(next: string) => {
        if (next && next !== value) onChange(next as T)
      }}
    >
      {options.map((option) => (
        <ToggleGroup.Item
          key={option.value}
          value={option.value}
          aria-label={option.title ?? option.label}
          title={option.title}
        >
          {option.label}
        </ToggleGroup.Item>
      ))}
    </ToggleGroup>
  )
}

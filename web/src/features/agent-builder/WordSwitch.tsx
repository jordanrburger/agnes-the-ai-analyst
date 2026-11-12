import { Switch } from '@keboola/design'

export interface WordSwitchProps {
  word: string
  checked: boolean
  label: string
  disabled?: boolean
  title?: string
  onChange: () => void
}

export function WordSwitch({ word, checked, label, disabled, title, onChange }: WordSwitchProps) {
  return (
    <span className="tw:flex tw:shrink-0 tw:items-center tw:gap-2 tw:text-sm" title={title}>
      <span>{word}</span>
      <Switch aria-label={label} checked={checked} disabled={disabled} onCheckedChange={onChange} />
    </span>
  )
}

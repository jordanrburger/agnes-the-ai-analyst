import { Button } from '@keboola/design'

export interface SaveButtonProps {
  verb: string
  saving: boolean
  disabled: boolean
  onSave: () => void
}

export function SaveButton({ verb, saving, disabled, onSave }: SaveButtonProps) {
  return (
    <Button disabled={saving || disabled} onClick={onSave}>
      {saving ? `${verb}…` : verb}
    </Button>
  )
}

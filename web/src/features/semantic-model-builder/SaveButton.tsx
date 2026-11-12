import { Button } from '@keboola/design'

export interface SaveButtonProps {
  verb: string
  saving: boolean
  busy?: boolean
  disabledReason?: string
  onSave: () => void
}

export function SaveButton({
  verb,
  saving,
  busy = false,
  disabledReason,
  onSave,
}: SaveButtonProps) {
  return (
    <Button disabled={saving || busy} disabledReason={disabledReason} onClick={onSave}>
      {saving ? `${verb}…` : verb}
    </Button>
  )
}

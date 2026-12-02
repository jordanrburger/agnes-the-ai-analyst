import { ConfirmAction } from '../../patterns/ConfirmAction'
import { confirmationLine, type UiCommand } from './model'

export interface CommandConfirmBarProps {
  command: UiCommand
  onAllow: () => void
  onDecline: () => void
}

export function CommandConfirmBar({ command, onAllow, onDecline }: CommandConfirmBarProps) {
  return (
    <ConfirmAction
      open
      title="An agent asks to act in this app"
      body={confirmationLine(command)}
      confirmLabel="Allow"
      cancelLabel="Decline"
      busy={false}
      onCancel={onDecline}
      onConfirm={onAllow}
    />
  )
}

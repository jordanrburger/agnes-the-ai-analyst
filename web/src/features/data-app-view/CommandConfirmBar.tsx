import { useEffect, useRef } from 'react'
import { Button } from '@keboola/design'
import { confirmationLine, type UiCommand } from './model'

export interface CommandConfirmBarProps {
  command: UiCommand
  onAllow: () => void
  onDecline: () => void
}

export function CommandConfirmBar({ command, onAllow, onDecline }: CommandConfirmBarProps) {
  const decline = useRef<HTMLButtonElement | null>(null)
  useEffect(() => {
    decline.current?.focus()
  }, [command.id])
  return (
    <div
      role="alertdialog"
      aria-label="An agent asks to act in this app"
      aria-describedby="app-command-confirm-line"
      className="tw:flex tw:shrink-0 tw:flex-wrap tw:items-center tw:gap-3 tw:border-t tw:bg-background tw:px-3 tw:py-2"
      onKeyDown={(event) => {
        if (event.key === 'Escape') onDecline()
      }}
    >
      <p id="app-command-confirm-line" className="tw:min-w-0 tw:flex-1 tw:text-sm">
        {confirmationLine(command)}
      </p>
      <Button ref={decline} variant="secondary" size="small" onClick={onDecline}>
        Decline
      </Button>
      <Button variant="primary" size="small" onClick={onAllow}>
        Allow
      </Button>
    </div>
  )
}

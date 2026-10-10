import { useBlocker } from '@tanstack/react-router'
import { ConfirmAction } from '../../patterns'

export function LeaveGuard({ dirty }: { dirty: boolean }) {
  const blocker = useBlocker({
    shouldBlockFn: () => dirty,
    enableBeforeUnload: () => dirty,
    withResolver: true,
  })
  const blocked = blocker.status === 'blocked'
  return (
    <ConfirmAction
      open={blocked}
      title="Leave with unsaved edits?"
      body="Edits you have not approved will be lost."
      confirmLabel="Leave"
      busy={false}
      onCancel={() => blocked && blocker.reset()}
      onConfirm={() => blocked && blocker.proceed()}
    />
  )
}

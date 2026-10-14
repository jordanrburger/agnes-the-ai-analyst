import { useBlocker } from '@tanstack/react-router'
import { ConfirmAction } from './ConfirmAction'

type GuardedLocation = { pathname: string; search: object }

function withoutParam(search: object, param: string): string {
  return JSON.stringify(
    Object.entries(search)
      .filter(([key]) => key !== param)
      .sort(([a], [b]) => a.localeCompare(b)),
  )
}

function onlyTabChanged(current: GuardedLocation, next: GuardedLocation, tabParam?: string) {
  if (!tabParam) return false
  return (
    current.pathname === next.pathname &&
    withoutParam(current.search, tabParam) === withoutParam(next.search, tabParam)
  )
}

export function LeaveGuard({ dirty, tabParam }: { dirty: boolean; tabParam?: string }) {
  const blocker = useBlocker({
    shouldBlockFn: ({ current, next }) => dirty && !onlyTabChanged(current, next, tabParam),
    enableBeforeUnload: () => dirty,
    withResolver: true,
  })
  const blocked = blocker.status === 'blocked'
  return (
    <ConfirmAction
      open={blocked}
      title="Leave with unsaved changes?"
      body="Changes you have not saved will be lost."
      confirmLabel="Leave"
      busy={false}
      onCancel={() => blocked && blocker.reset()}
      onConfirm={() => blocked && blocker.proceed()}
    />
  )
}

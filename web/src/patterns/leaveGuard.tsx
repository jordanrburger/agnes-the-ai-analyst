import { useBlocker } from '@tanstack/react-router'
import { ConfirmAction } from './ConfirmAction'

export type GuardedLocation = { pathname: string; search: object }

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

export function onlyParamsChanged(
  current: GuardedLocation,
  next: GuardedLocation,
  params: readonly string[],
) {
  const kept = (search: object) =>
    JSON.stringify(
      Object.entries(search)
        .filter(([key]) => !params.includes(key))
        .sort(([a], [b]) => a.localeCompare(b)),
    )
  return current.pathname === next.pathname && kept(current.search) === kept(next.search)
}

export interface LeaveCopy {
  title: string
  body: string
  confirmLabel: string
  cancelLabel?: string
}

const DEFAULT_COPY: LeaveCopy = {
  title: 'Leave with unsaved changes?',
  body: 'Changes you have not saved will be lost.',
  confirmLabel: 'Leave',
}

export type FormHost = 'DialogShell' | 'SidePanel' | 'PanelSteps' | 'FormPage' | 'BuilderShell'

export function hostedIn(host: FormHost): FormHost {
  return host
}

export function LeaveGuard({
  dirty,
  tabParam,
  samePage = false,
  allows,
  copy = DEFAULT_COPY,
}: {
  dirty: boolean
  tabParam?: string
  samePage?: boolean
  allows?: (current: GuardedLocation, next: GuardedLocation) => boolean
  copy?: LeaveCopy
}) {
  const blocker = useBlocker({
    shouldBlockFn: ({ current, next }) =>
      dirty &&
      !(samePage && current.pathname === next.pathname) &&
      !(allows?.(current, next) ?? false) &&
      !onlyTabChanged(current, next, tabParam),
    enableBeforeUnload: () => dirty,
    withResolver: true,
  })
  const blocked = blocker.status === 'blocked'
  return (
    <ConfirmAction
      open={blocked}
      title={copy.title}
      body={copy.body}
      confirmLabel={copy.confirmLabel}
      cancelLabel={copy.cancelLabel}
      busy={false}
      onCancel={() => blocked && blocker.reset()}
      onConfirm={() => blocked && blocker.proceed()}
    />
  )
}

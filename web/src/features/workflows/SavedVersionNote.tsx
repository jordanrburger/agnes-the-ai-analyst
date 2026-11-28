import { Note } from '../../patterns'
import { readinessHref } from './readiness'
import type { WorkflowShow } from './types'

export function SavedVersionNote({
  show,
  version,
  canActivate,
  onActivate,
  blockedReason,
  onDismiss,
}: {
  show: WorkflowShow
  version: number
  canActivate: boolean
  onActivate?: (version: number) => void
  blockedReason?: (version: number) => string | undefined
  onDismiss: () => void
}) {
  const blocked = blockedReason?.(version)
  return (
    <Note
      tone="neutral"
      role="status"
      heading={`Version ${version} is saved and not active`}
      actions={[
        { label: 'Check readiness', href: readinessHref(show.artifact_id, version, show.instance) },
        ...(onActivate && !blocked
          ? [{ label: `Activate version ${version}`, onClick: () => onActivate(version) }]
          : []),
      ]}
      onDismiss={onDismiss}
    >
      {show.active_version
        ? canActivate
          ? `Version ${show.active_version} still runs. Check that version ${version} is ready, then activate it.`
          : `Version ${show.active_version} still runs until the owner activates version ${version}. Check that it is ready first.`
        : canActivate
          ? 'Nothing runs until you activate it. Check that it is ready first.'
          : 'Nothing runs until the owner activates it. Check that it is ready first.'}
    </Note>
  )
}

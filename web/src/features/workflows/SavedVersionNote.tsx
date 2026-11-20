import { Note } from '../../patterns'
import { readinessHref } from './readiness'
import type { WorkflowShow } from './types'

export function SavedVersionNote({
  show,
  version,
  onActivate,
  blockedReason,
  onDismiss,
}: {
  show: WorkflowShow
  version: number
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
        { label: 'Check readiness', href: readinessHref(show.artifact_id, version) },
        ...(onActivate && !blocked
          ? [{ label: `Activate version ${version}`, onClick: () => onActivate(version) }]
          : []),
      ]}
      onDismiss={onDismiss}
    >
      {show.active_version
        ? `Version ${show.active_version} still runs. Check that version ${version} is ready, then activate it.`
        : 'Nothing runs until you activate it. Check that it is ready first.'}
    </Note>
  )
}

import type { ReactElement, ReactNode } from 'react'
import { Note } from '../../patterns'
import type { PackageOverview } from './types'

const MAX_NOTES = 2

export function packageNotes(overview: PackageOverview): ReactNode {
  const { tables, sharing, preview, group } = overview
  const notes: ReactElement<{ tone: 'warn' | 'neutral' }>[] = []
  if (preview) {
    notes.push(
      <Note key="preview" id="apd-preview-note" tone="neutral">
        <b>Fixing access for {preview.name}</b>
        {preview.groups.length > 0 && (
          <>
            {' '}
            — their groups: <b>{preview.groups.join(', ')}</b>
          </>
        )}
        . Share this package with one of them, then re-check the preview.
      </Note>,
    )
  } else if (group) {
    notes.push(
      <Note key="group" id="apd-group-note" tone="neutral">
        Opened from <b>{group.name}</b>'s access.{' '}
        {sharing.some((share) => share.group_id === group.group_id)
          ? `Sharing below shows every group this package reaches; ${group.name} is marked.`
          : `${group.name} doesn't have this package yet.`}
      </Note>,
    )
  }
  if (tables.length === 0) {
    notes.push(
      <Note key="no-tables" tone="warn">
        <b>This package carries no tables</b> — a package is what an analyst receives, and an empty
        one delivers nothing however it is shared.
      </Note>,
    )
  }
  if (sharing.length === 0) {
    notes.push(
      <Note key="unshared" id="apd-unshared-note" tone="warn">
        <b>Shared with nobody</b> — no analyst can see this package. Grant it to a group and it
        appears in their Library.
      </Note>,
    )
  }
  const warnings = notes.filter((n) => n.props.tone === 'warn')
  const context = notes.filter((n) => n.props.tone !== 'warn')
  return <>{[...warnings, ...context].slice(0, MAX_NOTES)}</>
}

import type { ReactElement, ReactNode } from 'react'
import { Note } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import type { PackageOverview } from './types'

const MAX_NOTES = 2

function names(tables: PackageOverview['tables']): string {
  return tables.map((t) => t.display_name || t.name).join(', ')
}

function sharingGives(tables: PackageOverview['tables']): string {
  const policied = tables.filter((t) => t.has_access_policy)
  const passthrough = tables.filter((t) => t.enforcement === 'passthrough')
  const parts = [
    `Sharing it gives every member of that group all ${pluralize(tables.length, 'table')}`,
  ]
  if (policied.length) parts.push(`an access policy filters ${names(policied)}`)
  if (passthrough.length)
    parts.push(`the source decides what each person sees in ${names(passthrough)}`)
  return `${parts.join('; ')}.`
}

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
        . Share this package with one of them, then re-check the preview. {sharingGives(tables)}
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

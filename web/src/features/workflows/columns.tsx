import { StatusMark, TitleCell, Timestamp, type Column, type IndexOrdering } from '../../patterns'
import { personLabel, workflowState } from './present'
import { ServiceIcon } from './ServiceWorkflows'
import type { Viewer, WorkflowListItem } from './types'

export const UNTITLED = 'Untitled workflow'

export function workflowTitle(row: { title?: string | null }): string {
  return row.title?.trim() || UNTITLED
}

export function ownerOf(row: WorkflowListItem, viewer: Viewer): string {
  if (!row.owner_user_id) return 'Nobody yet'
  return personLabel(row.owner_name, row.owner_email, row.owner_user_id, viewer)
}

export function versionText(row: WorkflowListItem): string {
  if (!row.latest_version) return 'No version saved'
  if (!row.active_version) return `Version ${row.latest_version}`
  return row.active_version === row.latest_version
    ? `Version ${row.active_version} is active`
    : `Version ${row.active_version} is active, ${row.latest_version} is saved`
}

export function searchText(row: WorkflowListItem): string[] {
  return [workflowTitle(row), row.owner_name ?? '', row.owner_email ?? '']
}

export const ORDERINGS: IndexOrdering<WorkflowListItem>[] = [
  {
    id: 'updated',
    label: 'Last changed',
    compare: (a, b) => b.updated_at.localeCompare(a.updated_at),
  },
  {
    id: 'name',
    label: 'Name',
    compare: (a, b) => workflowTitle(a).localeCompare(workflowTitle(b)),
  },
]

export function workflowColumns(viewer: Viewer, service = false): Column<WorkflowListItem>[] {
  return [
    {
      id: 'workflow',
      header: 'Workflow',
      cell: (row) => (
        <TitleCell
          href={`/workflows/${row.artifact_id}`}
          title={workflowTitle(row)}
          badge={row.instance ? <ServiceIcon /> : undefined}
        />
      ),
    },
    ...(service
      ? []
      : [{ id: 'owner', header: 'Owner', cell: (row: WorkflowListItem) => ownerOf(row, viewer) }]),
    { id: 'state', header: 'State', cell: (row) => <StatusMark {...workflowState(row)} quiet /> },
    { id: 'version', header: 'Version', cell: (row) => versionText(row) },
    { id: 'updated', header: 'Last changed', cell: (row) => <Timestamp value={row.updated_at} /> },
  ]
}

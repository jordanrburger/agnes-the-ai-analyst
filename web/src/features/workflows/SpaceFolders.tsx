import { FolderIcon } from '@keboola/design/icons'
import { AppLink, SpaceFolderCard } from '../../patterns'
import { pluralize } from '../../patterns/pluralize'
import { workflowTitle } from './columns'
import type { WorkflowListItem } from './types'

export interface WorkflowFolder {
  id: string
  title: string
  rows: WorkflowListItem[]
}

const SHEETS = 3

export function workflowFolders(rows: readonly WorkflowListItem[]): WorkflowFolder[] {
  const found = new Map<string, WorkflowFolder>()
  for (const row of rows) {
    for (const space of row.spaces ?? []) {
      const folder = found.get(space.id)
      if (folder) folder.rows.push(row)
      else found.set(space.id, { id: space.id, title: space.title, rows: [row] })
    }
  }
  return [...found.values()].sort(
    (a, b) => b.rows.length - a.rows.length || a.title.localeCompare(b.title),
  )
}

export function spaceTitle(rows: readonly WorkflowListItem[], id: string): string | undefined {
  for (const row of rows) {
    const space = (row.spaces ?? []).find((each) => each.id === id)
    if (space) return space.title
  }
  return undefined
}

function countText(folder: WorkflowFolder): string {
  return pluralize(folder.rows.length, 'workflow')
}

export function SpaceFolders({
  folders,
  layout,
  hrefFor,
}: {
  folders: readonly WorkflowFolder[]
  layout: 'cards' | 'table'
  hrefFor: (id: string) => string
}) {
  if (folders.length === 0) return null
  if (layout === 'table') {
    return (
      <ul
        aria-label="Spaces"
        className="tw:m-0 tw:mb-4 tw:flex tw:list-none tw:flex-col tw:gap-1 tw:p-0"
      >
        {folders.map((folder) => (
          <li key={folder.id}>
            <AppLink
              href={hrefFor(folder.id)}
              className="tw:flex tw:items-center tw:gap-2 tw:rounded tw:px-2 tw:py-1.5 tw:text-sm tw:no-underline tw:hover:bg-muted"
            >
              <FolderIcon aria-hidden size={16} className="tw:shrink-0" />
              <span className="tw:min-w-0 tw:truncate tw:font-semibold" title={folder.title}>
                {folder.title}
              </span>
              <span className="tw:text-muted-foreground">{countText(folder)}</span>
            </AppLink>
          </li>
        ))}
      </ul>
    )
  }
  return (
    <ul
      aria-label="Spaces"
      className="index-cards artifact-cards tw:m-0 tw:mb-6 tw:list-none tw:p-0"
    >
      {folders.map((folder) => (
        <li key={folder.id} className="index-card">
          <div className="artifact-card">
            <SpaceFolderCard
              seed={folder.id}
              titles={folder.rows.slice(0, SHEETS).map(workflowTitle)}
              pocket={(sheets) => (
                <AppLink href={hrefFor(folder.id)} tabIndex={-1} aria-hidden>
                  {sheets}
                </AppLink>
              )}
            />
            <div className="artifact-card__caption">
              <div className="artifact-card__name">
                <AppLink
                  href={hrefFor(folder.id)}
                  className="tw:min-w-0 tw:truncate tw:text-sm tw:font-semibold"
                  title={folder.title}
                >
                  {folder.title}
                </AppLink>
              </div>
              <span className="tw:text-xs tw:text-muted-foreground">{countText(folder)}</span>
            </div>
          </div>
        </li>
      ))}
    </ul>
  )
}

import type { ArtifactDetail, PageContext } from '../artifact-detail/api'

const EDIT_LEVELS: ReadonlySet<string> = new Set(['manage', 'editor', 'owner', 'admin'])
const SHOWN_EDITORS = 3

type ContentKind = ArtifactDetail['content_kind']

export function contentKind(
  artifact: { content_kind: ContentKind } | undefined,
): ContentKind | null {
  return artifact?.content_kind ?? null
}

export function isSheetArtifact(artifact: { content_kind: ContentKind } | undefined): boolean {
  return contentKind(artifact) === 'sheet'
}

export interface SheetEditors {
  names: string[]
  unlisted: number
}

export function sheetEditors(context: PageContext): SheetEditors {
  const groups = (context.shared_groups ?? [])
    .filter((group) => EDIT_LEVELS.has(group.level))
    .map((group) => group.name)
  const listed = context.shared_people ?? []
  const people = listed
    .filter((person) => EDIT_LEVELS.has(person.level))
    .map((person) => person.name)
  return {
    names: [context.owner_label, ...groups, ...people].filter((name) => name.trim() !== ''),
    unlisted: Math.max(0, context.shared_people_count - listed.length),
  }
}

export function editorsLine(editors: SheetEditors): string {
  const shown = editors.names.slice(0, SHOWN_EDITORS)
  const more = editors.names.length - shown.length + editors.unlisted
  if (more === 0) return shown.join(', ')
  return `${shown.join(', ')} and ${editors.unlisted > 0 ? 'up to ' : ''}${more} more`
}

export interface SheetEditState {
  readOnly: boolean
  reason: string | null
}

export function sheetEditState(input: {
  entry: PageContext['edit']
  trashed: boolean
  switchedOff: boolean
}): SheetEditState {
  if (input.trashed) {
    return { readOnly: true, reason: 'This artifact is in the trash, so its sheet is read-only.' }
  }
  if (input.switchedOff) {
    return {
      readOnly: true,
      reason: 'Editing sheets is turned off on this instance.',
    }
  }
  const entry = input.entry
  if (entry?.route === 'sheet' && entry.state === 'edit') return { readOnly: false, reason: null }
  if (entry?.route === 'sheet' && entry.state === 'final') {
    return { readOnly: true, reason: 'This artifact is final, so its sheet is read-only.' }
  }
  return {
    readOnly: true,
    reason: 'You cannot edit this sheet right now.',
  }
}

export const DROPPED_FEATURES: Record<string, string> = {
  charts: 'Charts and drawings',
  data_validation: 'Data validation rules',
  comments: 'Cell comments',
  pivot_tables: 'Pivot tables',
  tables: 'Formatted tables',
  external_links: 'Links to other workbooks',
  macros: 'Macros',
}

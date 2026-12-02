import { ApiError } from '../../api/errors'
import { pluralWord, pluralize } from '../../patterns/pluralize'
import { formatNumber } from '../../patterns/numberFormat'
import { unitLabel } from '../people/model'
import type { UnitChoice, UnitFields, UnitGroupPreview } from './api'

export interface UnitProblem {
  field: 'unit' | 'name' | undefined
  message: string
}

function codeOf(error: ApiError): string | undefined {
  const detail = error.detail
  if (detail && typeof detail === 'object' && 'error' in detail) {
    const code = (detail as { error: unknown }).error
    return typeof code === 'string' ? code : undefined
  }
  return undefined
}

export function unitProblem(error: unknown): UnitProblem {
  if (error instanceof ApiError) {
    const code = codeOf(error)
    if (code === 'unit_group_unit_unknown')
      return {
        field: 'unit',
        message: 'Nobody in the directory sits in that unit. Pick another unit.',
      }
    if (code === 'unit_groups_disabled')
      return { field: undefined, message: 'Groups from a unit are switched off on this instance.' }
    if (code === 'unit_group_not_found')
      return { field: undefined, message: 'This group no longer follows a unit.' }
    if (code === 'people_disabled' || code === 'directory_disabled')
      return { field: undefined, message: 'The People section is switched off on this instance.' }
    if (error.status === 409 && typeof error.detail === 'string')
      return { field: 'name', message: 'A group with this name already exists.' }
    if (code === 'super_admin_required' || error.detail === 'super_admin_required')
      return {
        field: undefined,
        message:
          'This group holds rights only a super admin grants, so only a super admin can change its unit.',
      }
    if (error.status === 403)
      return { field: undefined, message: 'Only an admin can create groups from a unit.' }
  }
  return {
    field: undefined,
    message: 'Something went wrong. Try again in a moment.',
  }
}

export function unitFollowText(group: UnitFields): string {
  if (!group.unit_path || group.unit_path.length === 0) return ''
  const unit = unitLabel(group.unit_path)
  return group.include_below === false ? `${unit} only` : `${unit} and everything below it`
}

export function isUnitGroup(group: UnitFields): boolean {
  return Boolean(group.unit_path && group.unit_path.length > 0)
}

export function sameChoice(a: UnitChoice | null, b: UnitChoice | null): boolean {
  if (!a || !b) return a === b
  return a.includeBelow === b.includeBelow && a.path.join('\u0000') === b.path.join('\u0000')
}

const NAMES_SHOWN = 5

export function previewText(preview: UnitGroupPreview, mode: 'create' | 'change'): string {
  const names = preview.sample.slice(0, NAMES_SHOWN)
  const rest = preview.would_join - names.length
  const who =
    names.length === 0
      ? ''
      : `: ${names.join(', ')}${rest > 0 ? ` and ${formatNumber(rest)} more` : ''}`
  const count = pluralize(preview.would_join, 'account')
  const head =
    mode === 'create'
      ? preview.would_join === 0
        ? 'No account would join now'
        : `${count} would join now${who}`
      : preview.would_join === 0
        ? 'No account would follow it'
        : `${count} would follow it${who}`
  const waiting =
    preview.without_account > 0
      ? ` ${pluralize(preview.without_account, 'person', 'people')} in that part of the tree ${pluralWord(preview.without_account, 'has', 'have')} no account yet and will join when their account pairs with the directory.`
      : ''
  const leaf = preview.unit_path[preview.unit_path.length - 1] ?? ''
  const bare = preview.bare_unit_only
  const pathless =
    bare > 0
      ? ` ${pluralize(bare, 'person', 'people')} in the directory ${pluralWord(bare, 'names', 'name')} only "${leaf}" without its path, so they don't join until the directory gives the full path.`
      : ''
  return `${head}.${waiting}${pathless}`
}

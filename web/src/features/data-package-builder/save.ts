import type { DataPackageBuilderApi, Grant, PackageFields } from './api'
import { questionList, type PackageDraft } from './draft'
import { pluralize } from '../../patterns/pluralize'

export interface CreateOutcome {
  id: string
  name: string
  failedGroups: number
  failedTables: number
}

function editableFields(draft: PackageDraft): Omit<PackageFields, 'slug'> {
  return {
    name: draft.name.trim(),
    description: draft.description.trim(),
    status: draft.status,
    category: draft.category.trim(),
    example_questions: questionList(draft.questions),
  }
}

function fields(draft: PackageDraft): PackageFields {
  return { ...editableFields(draft), slug: draft.slug }
}

function failures(results: PromiseSettledResult<unknown>[]): number {
  return results.filter((result) => result.status === 'rejected').length
}

export async function createPackage(
  api: DataPackageBuilderApi,
  draft: PackageDraft,
): Promise<CreateOutcome> {
  const created = await api.create(fields(draft))
  const [groups, tables] = await Promise.all([
    Promise.allSettled(
      Object.entries(draft.groups).map(([group, requirement]) =>
        api.grant(created.id, group, requirement),
      ),
    ),
    Promise.allSettled(draft.tables.map((table) => api.addTable(created.id, table))),
  ])
  return {
    id: created.id,
    name: draft.name.trim(),
    failedGroups: failures(groups),
    failedTables: failures(tables),
  }
}

export async function updatePackage(
  api: DataPackageBuilderApi,
  id: string,
  draft: PackageDraft,
  saved: PackageDraft,
  grants: Grant[],
): Promise<number> {
  await api.update(id, editableFields(draft))
  const byGroup = new Map(grants.map((grant) => [grant.group_id, grant]))
  const changes: Promise<unknown>[] = [
    ...draft.tables
      .filter((table) => !saved.tables.includes(table))
      .map((table) => api.addTable(id, table)),
    ...saved.tables
      .filter((table) => !draft.tables.includes(table))
      .map((table) => api.removeTable(id, table)),
  ]
  for (const [group, requirement] of Object.entries(draft.groups)) {
    const grant = byGroup.get(group)
    if (!grant) changes.push(api.grant(id, group, requirement))
    else if (grant.requirement !== requirement) changes.push(api.changeGrant(grant.id, requirement))
  }
  for (const grant of grants) {
    if (!(grant.group_id in draft.groups)) changes.push(api.revokeGrant(grant.id))
  }
  return failures(await Promise.allSettled(changes))
}

export function createFailureText(outcome: CreateOutcome): string | null {
  if (!outcome.failedGroups && !outcome.failedTables) return null
  const parts = [
    outcome.failedGroups
      ? `${pluralize(outcome.failedGroups, 'group was', 'groups were')} not granted`
      : '',
    outcome.failedTables
      ? `${pluralize(outcome.failedTables, 'table was', 'tables were')} not added`
      : '',
  ].filter(Boolean)
  return `“${outcome.name}” was created, but ${parts.join(' and ')}. Fix that on the package's page — creating it again would only make a duplicate.`
}

export function updateFailureText(failed: number): string | null {
  if (!failed) return null
  return `${pluralize(failed, 'change')} (tables or sharing) could not be applied. The other details were saved.`
}

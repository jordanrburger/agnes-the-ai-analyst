import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

type Schemas = components['schemas']

export type PolicyColumns = Schemas['PolicyBuilderColumnsResponse']
export type PolicyColumn = Schemas['PolicyBuilderColumn']
export type PolicyPreview = Schemas['PolicyPreviewResponse']
export type PolicyGroupsPreview = Schemas['PolicyPreviewGroupsResponse']
export type PolicyRevisions = Schemas['PolicyRevisionsResponse']
export type PolicyRevision = Schemas['PolicyRevision']
export type PolicyCompileBody = Schemas['PolicyCompileRequest']
export type Persona = { as_user: string } | { as_groups: string[] }

export interface PolicyGroup {
  name: string
  label: string
  detail?: string
}

export function policyGroups(rows: readonly Schemas['GroupResponse'][]): PolicyGroup[] {
  const named = rows.map((group) => ({
    name: group.name,
    label: group.display_name || group.name,
    directory: group.directory_name ?? '',
  }))
  const shared = new Set<string>()
  const seen = new Set<string>()
  for (const { label } of named) {
    const folded = label.toLowerCase()
    if (seen.has(folded)) shared.add(folded)
    seen.add(folded)
  }
  return named.map(({ name, label, directory }) => {
    const detail =
      directory && directory.toLowerCase() !== label.toLowerCase()
        ? directory
        : shared.has(label.toLowerCase()) && name !== label
          ? name
          : undefined
    return detail ? { name, label, detail } : { name, label }
  })
}

export function policyApi(api: ApiClient) {
  const path = (table_id: string) => ({ params: { path: { table_id } } })
  const update = (table_id: string, body: Omit<Schemas['UpdateTableRequest'], 'confirm_widen'>) =>
    unwrap(
      api.PUT('/api/admin/registry/{table_id}', {
        ...path(table_id),
        body: { confirm_widen: false, ...body },
      }),
    )
  return {
    groups: async (): Promise<PolicyGroup[]> =>
      policyGroups(await unwrap(api.GET('/api/admin/groups'))),
    columns: (table_id: string) =>
      unwrap(api.GET('/api/admin/registry/{table_id}/policy/columns', path(table_id))),
    compile: (table_id: string, body: PolicyCompileBody) =>
      unwrap(
        api.POST('/api/admin/registry/{table_id}/policy/compile', { ...path(table_id), body }),
      ),
    preview: (table_id: string, sql: string | null, persona: Persona) =>
      unwrap(
        api.POST('/api/admin/registry/{table_id}/policy/preview', {
          ...path(table_id),
          body: { ...(sql ? { sql } : {}), ...persona },
        }),
      ),
    previewGroups: (table_id: string, sql: string | null, groups?: string[]) =>
      unwrap(
        api.POST('/api/admin/registry/{table_id}/policy/preview-groups', {
          ...path(table_id),
          body: { ...(sql ? { sql } : {}), ...(groups ? { groups } : {}) },
        }),
      ),
    activity: async (table_id: string, action_prefix: string) =>
      (
        await unwrap(
          api.GET('/api/admin/activity', {
            params: {
              query: { resource: table_id, action_prefix, since_minutes: 43200, limit: 50 },
            },
          }),
        )
      ).rows,
    revisions: (table_id: string) =>
      unwrap(
        api.GET('/api/admin/registry/{table_id}/policy/revisions', {
          params: { path: { table_id }, query: { limit: 10 } },
        }),
      ),
    save: (table_id: string, sql: string, note: string, makeServerOnly: boolean) =>
      update(table_id, {
        access_policy_sql: sql,
        access_policy_note: note,
        ...(makeServerOnly ? { server_only: true } : {}),
      }),
    clear: (table_id: string) => update(table_id, { access_policy_sql: null }),
    makeServerOnly: (table_id: string) => update(table_id, { server_only: true }),
    setMapping: (table_id: string, policy_mapping: boolean) => update(table_id, { policy_mapping }),
  }
}

export type PolicyClient = ReturnType<typeof policyApi>

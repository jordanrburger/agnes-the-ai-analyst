import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { components } from '../../api/schema'

export type SourceSummary = components['schemas']['MCPSourceSummary']
export type ToolSummary = components['schemas']['MCPToolSummary']
export type MaterializeResult = components['schemas']['MCPMaterializeResult']
export type DataApp = components['schemas']['DataAppOut']
export type Group = components['schemas']['GroupResponse']

export function linkedAppsApi(api: ApiClient) {
  const tool = (tool_id: string) => ({ params: { path: { tool_id } } })
  const source = (source_id: string) => ({ params: { path: { source_id } } })
  return {
    sources: () => unwrap(api.GET('/api/admin/mcp-sources')),
    source: (source_id: string) =>
      unwrap(api.GET('/api/admin/mcp-sources/{source_id}', source(source_id))),
    setMode: (tool_id: string) =>
      unwrap(
        api.PUT('/api/admin/mcp-tools/{tool_id}', {
          ...tool(tool_id),
          body: { mode: 'materialize', schedule: 'daily 03:00' },
        }),
      ),
    materialize: (source_id: string, tool_id: string) =>
      unwrap(
        api.POST('/api/admin/mcp-sources/{source_id}/materialize', {
          ...source(source_id),
          body: { tool_id, lister: true },
        }),
      ),
    apps: (source_id: string) =>
      unwrap(
        api.GET('/api/data-apps', { params: { query: { kind: 'linked', source: source_id } } }),
      ),
    setProjectionMap: (tool_id: string, projection_map: Record<string, string> | null) =>
      unwrap(
        api.PUT('/api/admin/mcp-tools/{tool_id}/projection-map', {
          ...tool(tool_id),
          body: { projection_map },
        }),
      ),
    groups: () => unwrap(api.GET('/api/admin/groups')),
    grant: (group_id: string, slug: string) =>
      unwrap(
        api.POST('/api/admin/grants', {
          body: { group_id, resource_type: 'data_app', resource_id: slug },
        }),
      ),
  }
}

export type LinkedAppsApi = ReturnType<typeof linkedAppsApi>

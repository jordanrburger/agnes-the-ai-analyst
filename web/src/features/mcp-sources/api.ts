import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { MCPSource, UpdateMCPSourceRequest } from './types'

export function mcpSourcesApi(api: ApiClient) {
  return {
    list: (): Promise<MCPSource[]> => unwrap(api.GET('/api/admin/mcp-sources')),
    update: (source_id: string, body: UpdateMCPSourceRequest): Promise<MCPSource> =>
      unwrap(
        api.PUT('/api/admin/mcp-sources/{source_id}', {
          params: { path: { source_id } },
          body,
        }),
      ),
    remove: (source_id: string) =>
      unwrap(api.DELETE('/api/admin/mcp-sources/{source_id}', { params: { path: { source_id } } })),
  }
}

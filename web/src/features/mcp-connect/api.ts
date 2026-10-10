import type { ApiClient } from '../../api/client'
import { unwrap } from '../../api/errors'
import type { McpConnectConfig, McpConnectToken } from './types'

export function mcpConnectApi(api: ApiClient) {
  return {
    config: (): Promise<McpConnectConfig> => unwrap(api.GET('/api/mcp-connect')),
    issueToken: (): Promise<McpConnectToken> => unwrap(api.POST('/api/mcp-connect/token')),
  }
}
